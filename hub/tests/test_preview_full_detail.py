"""Full-detail previews (the viewer drew 19,161 of 976,722 triangles and was "woeful" next to Bambu Handy).

A caller that asks for full detail gets every triangle up to FULL_DETAIL_TRIANGLES; over the relay (1 MiB frame) the same
reply arrives as deflated chunks that reassemble byte-for-byte.
"""
import base64
import json
import struct
import zlib

import pytest

from printerpilot_hub import preview3mf as p
from printerpilot_hub.preview3mf import build_preview_chunk, build_preview_for, clamp_target

from test_server import hub  # noqa: F401


def _stl(path, n_squares):
    """A binary STL of n_squares * 2 triangles: a rippled sheet, so no two triangles are the same."""
    import random
    rng = random.Random(1)
    tris = []
    for i in range(n_squares):
        z = rng.random() * 5            # random heights: quantised noise does not deflate away, so a big mesh is several chunks
        j = lambda: rng.random() * 0.4
        a, b, c, d = (i + j(), j(), z), (i + 1 + j(), j(), z), (i + 1 + j(), 1 + j(), z + 0.2), (i + j(), 1 + j(), z + 0.2)
        tris += [(a, b, c), (a, c, d)]
    with open(path, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 1) + b"".join(struct.pack("<3f", *v) for v in t) + b"\0\0")
    return path


def test_the_default_target_still_simplifies_but_a_full_detail_ask_keeps_every_triangle(tmp_path):
    """MUTATION: clamp the ask back to PREVIEW_TARGET_TRIANGLES (the old ceiling) and the full reply comes back at ~150k."""
    f = _stl(tmp_path / "big.stl", 200_000)             # 400,000 triangles
    assert build_preview_for(f)["decimated_from"] == 400_000
    assert build_preview_for(f)["triangle_count"] < 400_000
    full = build_preview_for(f, p.FULL_DETAIL_TRIANGLES)
    assert full["triangle_count"] == 400_000 and "decimated_from" not in full


def test_a_mesh_past_the_full_detail_cap_is_still_simplified_not_refused(tmp_path):
    f = _stl(tmp_path / "huge.stl", 6_000)              # 12,000 triangles, against a cap of 5,000
    r = build_preview_for(f, 5_000)
    assert r["decimated_from"] == 12_000 and r["triangle_count"] <= 7_000


def test_clamp_allows_full_detail_and_nothing_above_it():
    assert clamp_target(p.FULL_DETAIL_TRIANGLES) == p.FULL_DETAIL_TRIANGLES
    assert clamp_target(p.FULL_DETAIL_TRIANGLES * 5) == p.FULL_DETAIL_TRIANGLES
    assert clamp_target(None) == p.PREVIEW_TARGET_TRIANGLES


def _unpack(raw):
    """The container's reader, written independently of pack_reply: head, then per part the planes in order."""
    assert raw[:4] == b"PPM1"
    hl = struct.unpack("<I", raw[4:8])[0]
    head = json.loads(raw[8:8 + hl])
    o = 8 + hl
    parts = []
    for pt in head["parts"]:
        nv, nt = pt["vertex_count"], pt["triangle_count"]
        xyz = []
        for axis in range(3):
            lo_p, hi_p = raw[o:o + nv], raw[o + nv:o + 2 * nv]
            o += 2 * nv
            lo, hi = pt["box_min"][axis], pt["box_max"][axis]
            xyz.append([lo + (((h << 8) | l) / 65535.0) * (hi - lo) for l, h in zip(lo_p, hi_p)])
        planes = [raw[o + k * 3 * nt:o + (k + 1) * 3 * nt] for k in range(4)]
        o += 12 * nt
        idx = [planes[0][i] | planes[1][i] << 8 | planes[2][i] << 16 | planes[3][i] << 24 for i in range(3 * nt)]
        parts.append((xyz, idx))
    assert o == len(raw)
    return head, parts


def test_a_chunk_always_fits_the_relay_frame_by_construction():
    assert p.RELAY_CHUNK_BYTES * 4 // 3 + 1024 < p.RELAY_REPLY_BYTES


def test_chunks_fit_the_relay_frame_and_reassemble_to_the_full_mesh(tmp_path):
    """MUTATION: make a chunk bigger than RELAY_CHUNK_BYTES, drop a plane, or break the offset arithmetic, and the frame
    check or the vertex-for-vertex comparison fails."""
    f = _stl(tmp_path / "big.stl", 100_000)
    n, got, i, fps = None, [], 0, set()
    while n is None or i < n:
        c = build_preview_chunk(f, p.FULL_DETAIL_TRIANGLES, i)
        n = c["chunks"]
        fps.add(c["fingerprint"])
        assert len(json.dumps(c)) < p.RELAY_REPLY_BYTES
        got.append(base64.b64decode(c["data"]))
        i += 1
    assert len(fps) == 1 and n > 1, "a mesh this size must come in several chunks, or this test pins nothing"
    head, parts = _unpack(zlib.decompress(b"".join(got), -15))
    want = build_preview_for(f, p.FULL_DETAIL_TRIANGLES)
    assert head["triangle_count"] == want["triangle_count"] == 200_000 and head["bounds"] == want["bounds"]
    wp = want["parts"][0]
    wv = struct.unpack(f"<{wp['vertex_count'] * 3}f", base64.b64decode(wp["vertices"]))
    wi = struct.unpack(f"<{wp['triangle_count'] * 3}I", base64.b64decode(wp["indices"]))
    xyz, idx = parts[0]
    assert list(idx) == list(wi)
    for axis in range(3):
        step = (max(wv[axis::3]) - min(wv[axis::3])) / 65535      # one quantisation step
        assert max(abs(a - b) for a, b in zip(xyz[axis], wv[axis::3])) <= step


def test_the_packed_form_is_much_smaller_than_the_json_it_replaces(tmp_path):
    """MUTATION: store the planes unquantised / skip the deflate and the ratio collapses."""
    f = _stl(tmp_path / "big.stl", 100_000)
    blob, _ = p._blob_for(f, p.FULL_DETAIL_TRIANGLES)
    assert len(blob) < 0.35 * len(json.dumps(build_preview_for(f, p.FULL_DETAIL_TRIANGLES)))


def test_a_chunk_that_does_not_exist_is_refused_in_words(tmp_path):
    f = _stl(tmp_path / "a.stl", 10)
    for bad in (-1, 5, True, "0"):
        with pytest.raises(p.PreviewError):
            build_preview_chunk(f, p.FULL_DETAIL_TRIANGLES, bad)


async def test_the_route_serves_chunks_and_a_plain_ask_is_unchanged(hub, tmp_path):  # noqa: F811
    f = _stl(tmp_path / "a.stl", 50)
    r = await hub.post("/v1/preview/model", json={"path": str(f), "max_triangles": p.FULL_DETAIL_TRIANGLES, "chunk": 0}, headers=hub.h)
    j = await r.json()
    assert r.status == 200 and j["chunk"] == 0 and j["chunks"] == 1 and j["data"]
    r = await hub.post("/v1/preview/model", json={"path": str(f)}, headers=hub.h)
    assert (await r.json())["triangle_count"] == 100
    r = await hub.post("/v1/preview/model", json={"path": str(f), "chunk": 9}, headers=hub.h)
    assert r.status == 422


DRAGON = __import__("pathlib").Path.home() / "Documents/PrinterPilot/Borealis-Fullsize_370mm-Version_Multicolor_v1.0.stl(2).3mf"


def test_owners_real_dragon_arrives_whole_and_in_the_files_own_colours():
    """The file's own `filament_colour` is lilac, black, yellow, white; paint 4 / 0C / 1C pick filaments 1 / 3 / 4 and unpainted
    triangles are filament 1. Handy's blue is the PRINTER's loaded filament, not anything in this file. MUTATION: decimate
    (target 150,000) and the count is 150k; break the paint lookup and the palette changes."""
    if not DRAGON.exists():
        pytest.skip(f"{DRAGON} is the user's own file and is not on this machine")
    r = build_preview_for(DRAGON, p.FULL_DETAIL_TRIANGLES)
    assert r["triangle_count"] == 976_722 and "decimated_from" not in r
    assert {x["colour"] for x in r["parts"]} == {"#D4B1DD", "#FFF144", "#FFFFFF", "#161616"}
    blob, _ = p._blob_for(DRAGON, p.FULL_DETAIL_TRIANGLES)
    assert len(blob) < 8_000_000                                   # single-digit MB over the relay (5.5 MB measured)
