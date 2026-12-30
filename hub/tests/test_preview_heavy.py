"""A detailed model is SIMPLIFIED for the viewer, never refused.

build 33, opening ``Macaroon_fidget-U1.3mf`` (2,335,132 triangles): a blank viewer reading "This model is too detailed to preview
on the phone. It has more than two million triangles."

The simplifier already existed; a 2,000,000-triangle cap in the READER stopped it from ever running on the files that
need it most. These tests pin the fix on a CONSTRUCTED 2.25-million-triangle 3MF (two objects, two colours, built
below, not downloaded) so they run anywhere; ``test_owners_real_macaroon_file`` repeats the headline check on his real
file when it is on the machine and says so loudly when it is not.

MUTATIONS each test is written to kill are named in its docstring.
"""
import hashlib
import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub import preview3mf as p

from test_server import hub  # noqa: F401

N = 750                                   # squares per side of each object's grid: 2 * 750 * 750 = 1,125,000 triangles
PER_OBJECT = 2 * N * N
TOTAL = 2 * PER_OBJECT                    # 2,250,000: past the old 2,000,000 refusal
RED, BLUE = "#D81E1E", "#1E5BD8"
DUMPLING = Path(os.environ.get("PP_HEAVY_MODEL", str(Path.home() / "code/pp-models/macaroon/Macaroon_fidget-U1.3mf")))


def _grid_object(oid: int, pindex: int, n: int = N) -> str:
    """A rippled square heightfield, 75 x 75 mm, N x N squares, two triangles each. Rippled so clustering has a surface
    to keep rather than a plane it could collapse to nothing."""
    out = [f'<object id="{oid}" type="model" pid="1" pindex="{pindex}"><mesh><vertices>']
    step = 75.0 / n
    for j in range(n + 1):
        out.append("".join(f'<vertex x="{i * step:.4f}" y="{j * step:.4f}" z="{((i + j) % 7) * 0.05:.3f}"/>'
                           for i in range(n + 1)))
    out.append("</vertices><triangles>")
    w = n + 1
    for j in range(n):
        row = []
        for i in range(n):
            a = j * w + i
            row.append(f'<triangle v1="{a}" v2="{a + 1}" v3="{a + w + 1}"/><triangle v1="{a}" v2="{a + w + 1}" v3="{a + w}"/>')
        out.append("".join(row))
    out.append("</triangles></mesh></object>")
    return "".join(out)


def _two_object_3mf(path: Path, n: int) -> Path:
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
             f'<basematerials id="1"><base name="r" displaycolor="{RED}"/><base name="b" displaycolor="{BLUE}"/></basematerials>'
             + _grid_object(2, 0, n) + _grid_object(3, 1, n) +
             '</resources><build><item objectid="2"/><item objectid="3" transform="1 0 0 0 1 0 0 0 1 100 0 0"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
                   '2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="r0" '
                   'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
    return path


@pytest.fixture(scope="module")
def heavy(tmp_path_factory) -> Path:
    """2.25 M triangles: past the old refusal. Read ONCE for the module (``heavy_reply``): it costs ~10 s a read."""
    return _two_object_3mf(tmp_path_factory.mktemp("heavy") / "two_objects_2250k.3mf", N)


@pytest.fixture(scope="module")
def heavy_reply(heavy) -> dict:
    return p._build_preview_for(heavy)


@pytest.fixture(scope="module")
def medium(tmp_path_factory) -> Path:
    """180,000 triangles: over the 150,000 target, so it is simplified and disk-cached like a heavy one, at a tenth of
    the cost. The cache, relay and file-untouched rules do not depend on the count being past two million."""
    return _two_object_3mf(tmp_path_factory.mktemp("medium") / "two_objects_180k.3mf", 212)


@pytest.fixture(autouse=True)
def fresh_memory_cache():
    p._CACHE.clear()
    yield
    p._CACHE.clear()


@pytest.fixture
def in_process(monkeypatch):
    """Build in THIS process (no file is "big"), for the tests that watch or patch the builder; the child process has its own
    tests in test_preview_prepared.py."""
    monkeypatch.setattr("printerpilot_hub.measured.CHILD_MIN_BYTES", 1 << 40)


def _xs(part: dict) -> tuple[float, float]:
    import base64
    from array import array
    v = array("f")
    v.frombytes(base64.b64decode(part["vertices"]))
    xs = v[0::3]
    return min(xs), max(xs)


def _fingerprint(path: Path) -> tuple[str, int, int]:
    st = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), st.st_mtime_ns, st.st_size


def test_a_model_past_two_million_triangles_is_simplified_not_refused(heavy_reply):
    """MUTATION: put MAX_TRIANGLES back to 2_000_000 -> PreviewError('too ...'), the dead end the user saw."""
    r = heavy_reply
    assert r["decimated_from"] == TOTAL
    assert 0.3 * p.PREVIEW_TARGET_TRIANGLES <= r["triangle_count"] <= 1.1 * p.PREVIEW_TARGET_TRIANGLES, r["triangle_count"]
    assert r["bounds"]["min"][0] == 0.0 and r["bounds"]["max"][0] == 175.0      # the WHOLE plate, both objects


def test_each_object_keeps_its_own_colour_and_its_own_place(heavy_reply):
    """Two objects, one per colour, 25 mm apart: after simplifying, each colour's geometry must still sit wholly on its
    own object. MUTATION: colour every surviving triangle by the first one in its cell (`out.add(..., soup.palette[0])`)
    -> one part, one colour."""
    r = heavy_reply
    assert r["coloured"] is True and r["colours"] == sorted([RED, BLUE])
    by = {part["colour"]: part for part in r["parts"]}
    assert set(by) == {RED, BLUE}
    lo, hi = _xs(by[RED])
    assert 0.0 <= lo and hi <= 75.0 + 1e-3, (lo, hi)
    lo, hi = _xs(by[BLUE])
    assert 100.0 - 1e-3 <= lo and hi <= 175.0 + 1e-3, (lo, hi)
    for part in r["parts"]:                       # neither object was simplified away
        assert part["triangle_count"] > 0.3 * r["triangle_count"] / 2


def test_the_second_look_is_a_cache_hit_and_a_restart_reads_it_from_disk(medium, monkeypatch, in_process):
    """First open builds; the second is served from memory; after a hub restart (memory cleared) from disk; an edited
    file (new mtime) is built again. MUTATION: drop `_disk_put` -> the post-restart open builds again and raises here."""
    first = p.build_preview_for(medium)
    assert list((Path(os.environ["PRINTERPILOT_DATA_DIR"]) / "preview-cache").glob("*.json")), "kept on disk"

    def must_not_build(*_a, **_k):
        raise AssertionError("rebuilt a preview that was cached")

    real = p._build_preview_for
    monkeypatch.setattr(p, "_build_preview_for", must_not_build)
    assert p.build_preview_for(medium) is first
    p._CACHE.clear()                               # the hub restarted
    again = p.build_preview_for(medium)
    assert again == json.loads(json.dumps(first))

    built = []
    monkeypatch.setattr(p, "_build_preview_for", lambda *a, **k: built.append(1) or real(*a, **k))
    st = medium.stat()
    os.utime(medium, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    p.build_preview_for(medium)
    assert built == [1], "a changed file is read again, not served stale"


def test_two_asks_for_the_same_file_at_once_build_it_once(medium, monkeypatch, in_process):
    """The print sheet's picture and the viewer ask within a second of each other. MUTATION: drop the per-file lock in
    build_preview_for -> two builds, twice the peak memory."""
    import threading
    real, calls = p._build_preview_for, []

    def slow(*a, **k):
        calls.append(1)
        time.sleep(0.5)
        return real(*a, **k)

    monkeypatch.setattr(p, "_build_preview_for", slow)
    out: list[dict] = []
    ts = [threading.Thread(target=lambda: out.append(p.build_preview_for(medium))) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1 and out[0] is out[1]


def test_the_file_itself_is_never_touched(medium):
    """The preview is a picture of the file; the file used for slicing and printing must come out byte-for-byte and
    timestamp-for-timestamp as it went in."""
    before = _fingerprint(medium)
    p.build_preview_for(medium)
    p.build_preview_for(medium, p.RELAY_TARGET_TRIANGLES)
    assert _fingerprint(medium) == before


def test_the_relay_asks_for_less_and_gets_a_reply_that_fits_its_frame(medium):
    """The phone's relay client asks for RELAY_TARGET_TRIANGLES; the reply, sealed (about 4/3 of its bytes), must fit
    the relay's frame or relay_client turns it into a 413. MUTATION: ignore `target` in build_preview_for -> a ~3 MB
    reply."""
    from printerpilot_hub.relay_client import MAX_FRAME_BYTES
    r = p.build_preview_for(medium, p.RELAY_TARGET_TRIANGLES)
    size = len(json.dumps(r, separators=(",", ":")))
    assert r["decimated_from"] == 2 * 2 * 212 * 212 and r["triangle_count"] <= 1.1 * p.RELAY_TARGET_TRIANGLES
    assert size <= p.RELAY_REPLY_BYTES and size * 4 / 3 + 1024 < MAX_FRAME_BYTES, size
    assert set(r["colours"]) == {RED, BLUE}


def test_the_asked_target_is_honoured_before_any_byte_check(medium, monkeypatch):
    """With the byte budget out of the way, a caller asking for 20,000 gets about 20,000, not the full 150,000.
    MUTATION: build the first reply at the default target (`_preview_from(soup)`) -> ~150,000 here."""
    monkeypatch.setattr(p, "RELAY_REPLY_BYTES", 10**9)
    r = p.build_preview_for(medium, 20_000)
    assert r["triangle_count"] <= 22_000, r["triangle_count"]


def test_a_relay_reply_still_too_big_in_bytes_is_simplified_again(medium, monkeypatch, in_process):
    """Triangles are a proxy for bytes. When the reply at the asked target is still over the byte budget, the hub
    simplifies further rather than letting the relay refuse it. MUTATION: delete the while loop in _build_preview_for."""
    monkeypatch.setattr(p, "RELAY_REPLY_BYTES", 150_000)
    r = p.build_preview_for(medium, p.RELAY_TARGET_TRIANGLES)
    assert len(json.dumps(r, separators=(",", ":"))) <= 150_000
    assert r["triangle_count"] >= 0.3 * p.MIN_TARGET_TRIANGLES


@pytest.mark.parametrize("asked,want", [(None, 150_000), ("30000", 150_000), (True, 150_000), (1, 5_000),
                                        (30_000, 30_000), (10**9, p.FULL_DETAIL_TRIANGLES)])
def test_max_triangles_is_clamped_and_a_bad_value_only_costs_size(asked, want):
    assert p.clamp_target(asked) == want


async def test_the_route_passes_max_triangles_through(hub, tmp_path):  # noqa: F811
    """MUTATION: drop `body.get("max_triangles")` from preview_model -> both replies are the same size."""
    from test_preview_model import binary_stl
    tris = []
    for i in range(150):
        for j in range(150):
            a, b, c, d = (i, j, 0), (i + 1, j, 0), (i + 1, j + 1, (i + j) % 3), (i, j + 1, 0)
            tris += [(a, b, c), (a, c, d)]
    path = binary_stl(tmp_path / "grid.stl", tris)                  # 45,000 triangles
    full = await (await hub.post("/v1/preview/model", json={"path": str(path)}, headers=hub.h)).json()
    small = await (await hub.post("/v1/preview/model", json={"path": str(path), "max_triangles": 6000},
                                  headers=hub.h)).json()
    assert full["triangle_count"] == 45_000 and "decimated_from" not in full
    assert small["decimated_from"] == 45_000 and small["triangle_count"] < 10_000


def test_a_heavy_stl_is_simplified_too(tmp_path, monkeypatch):
    """The STL path had the same two-million refusal. A 2.1-million-triangle binary STL now comes back simplified.
    MUTATION: restore `if n > 2_000_000: raise` in read_stl_triangles."""
    import struct
    n = 2_100_000
    rec = struct.Struct("<12fH")
    buf = bytearray(b"x" * 80 + struct.pack("<I", n))
    side = 1025
    for k in range(n):
        i, j = k % side, (k // side)
        z = (i + j) % 5 * 0.1
        buf += rec.pack(0, 0, 1, i * 0.1, j * 0.1, z, i * 0.1 + 0.1, j * 0.1, z, i * 0.1, j * 0.1 + 0.1, z, 0)
    path = tmp_path / "dense.stl"
    path.write_bytes(bytes(buf))
    r = p.build_preview_for(path)
    assert r["decimated_from"] == n and r["triangle_count"] <= 1.1 * p.PREVIEW_TARGET_TRIANGLES


def test_owners_real_macaroon_file():
    """The file from the report, when it is on this Mac. NOT committed (35 MB, a MakerWorld designer's model)."""
    if not DUMPLING.is_file():
        pytest.skip(f"SKIPPED, NOT PASSED: {DUMPLING} is not on this machine (set PP_HEAVY_MODEL). The constructed "
                    "2.25 M-triangle tests above carry the guarantee.")
    before = _fingerprint(DUMPLING)
    t = time.monotonic()
    soup = p.read_triangles(DUMPLING)
    r = p._preview_from(soup)
    took = time.monotonic() - t
    assert r["decimated_from"] == 2_333_692                 # printable triangles (the XML holds 2,335,132; 1,440 are a modifier)
    assert r["triangle_count"] <= 1.1 * p.PREVIEW_TARGET_TRIANGLES
    assert r["colours"] == ["#000000", "#AE96D4", "#E8AFCF", "#FFFFFF"]
    relay = p._preview_from(soup, p.RELAY_TARGET_TRIANGLES)
    assert len(json.dumps(relay, separators=(",", ":"))) <= p.RELAY_REPLY_BYTES
    assert _fingerprint(DUMPLING) == before
    print(f"DUMPLING {r['triangle_count']} of {r['decimated_from']} triangles in {took:.1f} s; "
          f"relay {relay['triangle_count']} triangles")
