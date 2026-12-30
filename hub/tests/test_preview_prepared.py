"""The viewer's model opens fast and clean: quadric simplification with colour kept, a preview prepared ahead
under the same key the viewer asks with, built outside the hub, and no refusal for a count the simplifier can handle.

Each test names the change that turns it red."""
import base64
import json
import math
import os
import subprocess
import sys
import zipfile
from array import array
from pathlib import Path

import pytest

from printerpilot_hub import measured, preview3mf as p

from test_preview_heavy import _two_object_3mf
from test_server import hub  # noqa: F401

RED, BLUE = "#D81E1E", "#1E5BD8"
FULL = p.FULL_DETAIL_TRIANGLES


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_DATA_DIR", str(tmp_path / "data"))
    for c in (p._CACHE, p._FULL_CACHE, p._BLOBS, p._OPENING):
        c.clear()
    yield
    for c in (p._CACHE, p._FULL_CACHE, p._BLOBS, p._OPENING):
        c.clear()


def torus(n=240, m=120, inner=9.4):
    """A closed thin-walled ring (a torus inside a torus, walls 0.6 mm), the shape clustering folds into itself."""
    verts, tris = [], []
    for r, flip in ((10.0, False), (inner, True)):
        base = len(verts)
        for i in range(n):
            u = 2 * math.pi * i / n
            for j in range(m):
                v = 2 * math.pi * j / m
                verts.append(((30 + r * math.cos(v)) * math.cos(u), (30 + r * math.cos(v)) * math.sin(u), r * math.sin(v)))
        for i in range(n):
            for j in range(m):
                a, b = base + i * m + j, base + ((i + 1) % n) * m + j
                c, d = base + ((i + 1) % n) * m + (j + 1) % m, base + i * m + (j + 1) % m
                for t in ((a, b, c), (a, c, d)):
                    tris.append(t[::-1] if flip else t)
    return verts, tris


def write_3mf(path, objects, items=None, extra=None):
    """``objects``: (vertices, triangles, per-triangle p1 or None). Colour group 1 is red then blue."""
    res = [f'<basematerials id="1"><base name="r" displaycolor="{RED}"/><base name="b" displaycolor="{BLUE}"/></basematerials>']
    for n, (verts, tris, paint) in enumerate(objects, start=2):
        res.append(f'<object id="{n}" type="model" pid="1" pindex="0"><mesh><vertices>\n')
        res += [f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>\n' for x, y, z in verts]
        res.append("</vertices><triangles>\n")
        res += [f'<triangle v1="{a}" v2="{b}" v3="{c}"' + (f' pid="1" p1="{paint[i]}"' if paint else "") + "/>\n"
                for i, (a, b, c) in enumerate(tris)]
        res.append("</triangles></mesh></object>")
    items = items or "".join(f'<item objectid="{n + 2}"/>' for n in range(len(objects)))
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>' + "".join(res) +
             f'</resources><build>{items}</build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", model)
        for name, text in (extra or {}).items():
            z.writestr(name, text)
    return path


def mesh_of(reply):
    """[(colour, vertices, triangles)] of a reply."""
    out = []
    for part in reply["parts"]:
        v, i = array("f"), array("I")
        v.frombytes(base64.b64decode(part["vertices"]))
        i.frombytes(base64.b64decode(part["indices"]))
        out.append((part["colour"], [tuple(v[k:k + 3]) for k in range(0, len(v), 3)],
                    [tuple(i[k:k + 3]) for k in range(0, len(i), 3)]))
    return out


def open_edges(reply):
    """Edges not shared by exactly two triangles, over the whole model (colour parts joined by position)."""
    count = {}
    for _c, verts, tris in mesh_of(reply):
        for t in tris:
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                e = tuple(sorted((tuple(round(x, 3) for x in verts[a]), tuple(round(x, 3) for x in verts[b]))))
                count[e] = count.get(e, 0) + 1
    return sum(1 for n in count.values() if n != 2)


def test_a_closed_thin_walled_shape_stays_closed_when_simplified(tmp_path):
    """MUTATION: simplify with ``_cluster_np`` -> the walls fold into each other and hundreds of edges are open."""
    verts, tris = torus()
    r = p.build_preview(write_3mf(tmp_path / "ring.3mf", [(verts, tris, None)]), 8_000)
    assert r["decimated_from"] == len(tris) and r["triangle_count"] <= 8_100
    assert open_edges(r) == 0


def test_a_mesh_too_big_for_one_call_is_collapsed_in_slabs_that_still_join(tmp_path, monkeypatch):
    """The library's memory grows with the mesh and a process past 2 GB may be ended, so a huge mesh is done in slabs.
    MUTATIONS: ``hold_border=False`` -> the slabs come apart (open edges); drop the slabbing -> no slab is collapsed."""
    monkeypatch.setattr(p, "QUADRIC_CHUNK_TRIANGLES", 7_000)
    held = []
    real = p._collapse

    def spy(fs, V, T, C, target, hold_border=False):
        held.append((len(T), hold_border))
        return real(fs, V, T, C, target, hold_border)

    monkeypatch.setattr(p, "_collapse", spy)
    verts, tris = torus()
    r = p.build_preview(write_3mf(tmp_path / "ring.3mf", [(verts, tris, None)]), 8_000)
    slabs = [n for n, h in held if h]
    assert len(slabs) == -(-len(tris) // 7_000) and max(slabs) <= 7_000
    assert r["triangle_count"] <= 8_100 and open_edges(r) == 0


@pytest.mark.parametrize("slab", [p.QUADRIC_CHUNK_TRIANGLES, 7_000])
def test_each_triangle_of_a_painted_mesh_keeps_its_own_colour(tmp_path, monkeypatch, slab):
    """Red above the middle, blue below, whole and in slabs. MUTATION: give every triangle ``C[0]`` -> half are wrong."""
    monkeypatch.setattr(p, "QUADRIC_CHUNK_TRIANGLES", slab)
    verts, tris = torus(inner=4.0)
    paint = [0 if sum(verts[i][2] for i in t) > 0 else 1 for t in tris]
    r = p.build_preview(write_3mf(tmp_path / "paint.3mf", [(verts, tris, paint)]), 8_000)
    total = wrong = 0
    for colour, v, t in mesh_of(r):
        for tri in t:
            z = sum(v[i][2] for i in tri) / 3
            total += 1
            wrong += (colour == RED) != (z > 0) and abs(z) > 0.5
    assert r["colours"] == sorted([RED, BLUE]) and wrong / total < 0.01, (wrong, total)


@pytest.mark.parametrize("broken", ["missing", "raises"])
def test_without_a_working_library_the_preview_is_still_made_and_it_is_said(tmp_path, monkeypatch, caplog, broken):
    """MUTATION: remove either ``except`` in ``_simplify`` -> the customer gets an error instead of a model."""
    if broken == "missing":
        monkeypatch.setitem(sys.modules, "fast_simplification", None)
        monkeypatch.setattr(p, "_warned_no_quadric", False)
    else:
        import fast_simplification
        monkeypatch.setattr(fast_simplification, "simplify", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    verts, tris = torus()
    r = p.build_preview(write_3mf(tmp_path / "ring.3mf", [(verts, tris, None)]), 8_000)
    assert 0 < r["triangle_count"] <= 9_000
    assert "clustering" in caplog.text


def test_a_count_the_simplifier_can_handle_is_not_refused(tmp_path, monkeypatch):
    """More triangles than may be held in full, placed once. MUTATION: read a preview with the ``MAX_TRIANGLES`` limit."""
    monkeypatch.setattr(p, "MAX_TRIANGLES", 1_000)
    verts, tris = torus(60, 30)
    path = write_3mf(tmp_path / "ring.3mf", [(verts, tris, None)])
    assert p.build_preview_for(path, 5_000)["decimated_from"] == len(tris)     # the route the apps use
    with pytest.raises(p.PreviewError):
        p.read_triangles(path)                                    # a caller that needs them all in full still may not


@pytest.mark.parametrize("chunk", [61, 4096, 4 * 1024 * 1024])
def test_the_fast_read_gives_exactly_what_the_element_by_element_read_gives(tmp_path, monkeypatch, chunk):
    """Plain lines, painted lines and a comment, cut into chunks anywhere. MUTATION: drop the leftover of a chunk in
    ``_bulk_chunks``, or skip the ``budget`` / ``attr`` bookkeeping of ``_bulk``."""
    verts, tris = torus(20, 10)
    plain = write_3mf(tmp_path / "a.3mf", [(verts, tris, None), (verts, tris, [i % 2 for i in range(len(tris))])])
    with zipfile.ZipFile(plain) as z:
        model = z.read("3D/3dmodel.model").decode()
    model = model.replace("<triangles>\n", "<triangles>\n<!-- a note -->\n", 1)
    with zipfile.ZipFile(tmp_path / "b.3mf", "w") as z:
        z.writestr("3D/3dmodel.model", model)
    monkeypatch.setattr(p, "_BULK_CHUNK", chunk)
    used = []
    real = p._bulk_values
    monkeypatch.setattr(p, "_bulk_values", lambda *a: used.append(real(*a)) or used[-1])
    for path in (plain, tmp_path / "b.3mf"):
        fast = p.read_scene(path).expand()
        with monkeypatch.context() as m:
            m.setattr(p, "_bulk_values", lambda *a: None)
            slow = p.read_scene(path).expand()
        assert fast.xyz == slow.xyz and fast.col == slow.col and fast.palette == slow.palette
        assert len(fast) == 2 * len(tris)
    assert any(v is not None for v in used), "the fast path was never taken"


@pytest.mark.parametrize("line", ['<vertex x="1" y="nope" z="3"/>', '<vertex x="1" y="" z="3 4"/>',
                                  '<vertex x="1" y="2" z="3"/> 7 '])
def test_the_fast_read_does_not_accept_what_is_not_a_plain_list_of_numbers(line):
    """MUTATION: take the numbers without checking the shape of the lines."""
    good = b'<vertex x="1" y="2" z="3"/>\n'
    assert p._bulk_values(good * 2, b"vertices").tolist() == [1, 2, 3, 1, 2, 3]
    got = p._bulk_values(good + line.encode(), b"vertices")
    assert got is None


@pytest.fixture(scope="module")
def big(tmp_path_factory) -> Path:
    """180,000 triangles and over ``CHILD_MIN_BYTES``: handled like the customer's big files."""
    path = _two_object_3mf(tmp_path_factory.mktemp("big") / "big.3mf", 212)
    assert path.stat().st_size >= measured.CHILD_MIN_BYTES
    return path


def _must_not(*_a, **_k):
    raise AssertionError("this should have been read from disk, not built")


def test_what_is_prepared_ahead_is_what_the_viewer_then_reads(big, monkeypatch):
    """MUTATION: give ``has_preview`` (or the head start) a key of its own -> still "missing" after preparing, and the
    open builds again."""
    assert measured.needs_measuring(big, measure=False)[1] is True
    assert measured.previews_in_child(big, list(measured.preview_targets()), ahead=True) is True
    assert measured.needs_measuring(big, measure=False)[1] is False
    monkeypatch.setattr(p, "_build_preview_for", _must_not)
    monkeypatch.setattr(measured, "previews_in_child", _must_not)
    first = p.build_preview_chunk(big, 3_000_000, 0, open_plate=True)          # exactly what the phone sends
    assert first["chunk"] == 0 and first["bytes"] > 0
    assert p.build_preview_for(big, 3_000_000)["triangle_count"] == 179_776     # the desktop's ask
    assert p.build_preview_for(big)["triangle_count"] < 179_776                 # an older phone's first ask
    assert p.build_preview_for(big, p.RELAY_TARGET_TRIANGLES)["triangle_count"] <= 33_000


def test_a_big_file_is_built_outside_the_hub(big, monkeypatch):
    """MUTATION: drop the child from ``_make`` -> the hub builds it itself."""
    monkeypatch.setattr(p, "_build_preview_for", _must_not)
    r = p.build_preview_for(big, 20_000)
    assert r["decimated_from"] == 179_776
    assert p.has_preview(big, FULL), "and the good one came from the same read"


def test_a_child_that_refuses_the_file_says_why(tmp_path):
    """MUTATION: drop ``REFUSED_EXIT`` -> the hub reads the whole bad file a second time itself."""
    path = tmp_path / "bad.3mf"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", "<model><resources></resources><build></build></model>")
    with pytest.raises(p.PreviewError) as e:
        measured.previews_in_child(path, [FULL])
    assert "nothing on its build plate" in e.value.reason


def test_someone_waiting_ends_the_head_start_on_that_file(big, monkeypatch):
    """MUTATION: remove ``_stop_head_start`` from ``previews_in_child``."""
    slow = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    measured._ahead[str(big.resolve())] = slow
    try:
        measured.previews_in_child(big, [FULL])
        assert slow.wait(timeout=10) != 0
    finally:
        if slow.poll() is None:
            slow.kill()


def two_plates(path):
    """Plate 1: a small ring. Plate 2: a big one (the plate the viewer opens on)."""
    small, large = torus(40, 20), torus(80, 40)
    cfg = ('<config><plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="2"/>'
           '</model_instance></plate><plate><metadata key="plater_id" value="2"/><model_instance>'
           '<metadata key="object_id" value="3"/></model_instance></plate></config>')
    return write_3mf(path, [(*small, None), (*large, None)],
                     items='<item objectid="2" transform="0.3 0 0 0 0.3 0 0 0 0.3 0 0 0"/><item objectid="3"/>',
                     extra={"Metadata/model_settings.config": cfg})


async def test_the_first_ask_of_a_file_of_plates_is_answered_with_the_plate_it_opens_on(hub, tmp_path):  # noqa: F811
    """MUTATION: ignore ``open_plate`` in the route, or open on the first plate instead of the biggest."""
    path = two_plates(tmp_path / "plates.3mf")

    async def ask(**body):
        return await (await hub.post("/v1/preview/model", json={"path": str(path), **body}, headers=hub.h)).json()

    assert (await ask(open_plate=True))["plate"] == 2
    assert (await ask())["plate"] is None, "without it, the whole file as before"
    assert (await ask(plate=1, open_plate=True))["plate"] == 1, "a plate the person chose wins"
    one = await ask(open_plate=True, chunk=0, max_triangles=3_000_000)
    assert one == await ask(plate=2, chunk=0, max_triangles=3_000_000)


def test_the_kept_packed_form_reads_back_as_the_reply(tmp_path):
    verts, tris = torus(30, 15)
    r = p.build_preview(write_3mf(tmp_path / "r.3mf", [(verts, tris, [i % 2 for i in range(len(tris))])]), 150_000)
    back = p.unpack_reply(p.pack_reply(r))
    assert {k: v for k, v in back.items() if k != "parts"} == {k: v for k, v in r.items() if k != "parts"}
    for (c1, v1, t1), (c2, v2, t2) in zip(mesh_of(r), mesh_of(back)):
        assert c1 == c2 and t1 == t2
        assert max(abs(a - b) for x, y in zip(v1, v2) for a, b in zip(x, y)) < 0.002


def test_a_head_start_never_pushes_out_a_newer_files_preview(tmp_path, monkeypatch):
    """MUTATION: stamp a head start's entry "now" (drop ``born``) -> the old file's preview evicts the new one's."""
    reply = {"parts": [{"colour": None, "x": "y" * 1000}], "triangle_count": 1, "decimated_from": 2}
    monkeypatch.setattr(p, "DISK_CACHE_MAX_BYTES", 1_100)
    new, old = tmp_path / "new.3mf", tmp_path / "old.3mf"
    new.write_bytes(b"n")
    old.write_bytes(b"o")
    os.utime(new, (2_000_000_000 - 1_000_000_000, 1_000_000_000))
    os.utime(old, (1_000, 1_000))
    p._disk_put(p.preview_key(new), reply, born=new.stat().st_mtime)
    assert p.worth_preparing(old) is False, "full, and everything kept is newer: not worth working out"
    p._disk_put(p.preview_key(old), reply, born=old.stat().st_mtime)
    assert p.has_preview(new) and not p.has_preview(old)


def test_files_kept_outside_the_folder_are_prepared_too(tmp_path, big):
    """MUTATION: ignore ``extra`` in ``unmeasured`` -> Library files and kept print files wait until they are opened."""
    folder = tmp_path / "folder"
    folder.mkdir()
    assert measured.unmeasured(folder, set(), [big, tmp_path / "gone.3mf"]) == [(big, [], True)]


def test_a_cache_full_of_an_older_versions_previews_does_not_stop_files_being_prepared(tmp_path, monkeypatch):
    """MUTATION: count every file in the folder alike -> after an upgrade nothing is prepared until the dead entries age out."""
    reply = {"parts": [{"colour": None, "x": "y" * 1000}], "triangle_count": 1, "decimated_from": 2}
    monkeypatch.setattr(p, "DISK_CACHE_MAX_BYTES", 1_500)
    d = p._disk_cache_dir()
    d.mkdir(parents=True)
    dead = d / "0123456789abcdef0123456789abcdef.json"
    dead.write_bytes(b"z" * 1_400)
    model = tmp_path / "old.3mf"
    model.write_bytes(b"o")
    os.utime(model, (1_000, 1_000))
    assert p.worth_preparing(model) is True
    p._disk_put(p.preview_key(model), reply, born=model.stat().st_mtime)
    assert p.has_preview(model) and not dead.exists(), "the dead entry goes, not the new one"


def test_a_model_only_the_preview_process_can_handle_is_not_blamed_on_a_made_up_ceiling(big, monkeypatch):
    """MUTATION: let the stand-in's own ceiling through -> "more than 8 million triangles" for a file that is allowed."""
    monkeypatch.setattr(measured, "previews_in_child", lambda *a, **k: False)
    monkeypatch.setattr(p, "MAX_TRIANGLES", 1_000)
    with pytest.raises(p.PreviewError) as e:
        p.build_preview_for(big, FULL)
    assert "million" not in f"{e.value.reason} {e.value.fix}" and "Try again" in e.value.fix
