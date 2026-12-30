"""Shared pieces for the mesh-work tests: meshes built with numpy alone (the hub's test interpreter has no trimesh), a way to
find an interpreter that HAS the mesh tools, and a reader that checks a finished STL is a closed, outward-facing solid.

Nothing here imports trimesh or manifold3d: the tests must not be able to pass because the test code and the code under test
share a library bug. The checks on the output are written independently (an edge-pairing count and a signed volume)."""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

REAL_DIR = Path.home() / "Documents" / "PrinterPilot"


def _imports_tools(python: str) -> bool:
    try:
        return subprocess.run([python, "-I", "-c", "import trimesh, manifold3d, numpy, lxml"], capture_output=True,
                              timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_cached: list[str | None] = []


def mesh_python() -> str | None:
    if not _cached:
        cands = [os.environ.get("PRINTERPILOT_CAD_PYTHON"), sys.executable]
        _cached.append(next((c for c in cands if c and Path(c).is_file() and _imports_tools(c)), None))
    return _cached[0]


def require_mesh_tools() -> str:
    """The interpreter that has trimesh and manifold3d; skip, or with REQUIRE_CAD=1 FAIL, when there is none."""
    py = mesh_python()
    if py is None:
        if os.environ.get("REQUIRE_CAD") == "1":
            pytest.fail("REQUIRE_CAD=1 but no interpreter has trimesh and manifold3d (install hub/requirements-cad.txt "
                        "and set PRINTERPILOT_CAD_PYTHON)", pytrace=False)
        pytest.skip("no interpreter with trimesh and manifold3d (set PRINTERPILOT_CAD_PYTHON)", allow_module_level=True)
    return py


def real_file(name: str) -> Path:
    """One of the customer's own models, or a skip (a FAILURE with REQUIRE_REAL_MESHES=1, so a lost fixture cannot
    quietly turn the real-file tests into nothing)."""
    p = REAL_DIR / name
    if not p.is_file():
        if os.environ.get("REQUIRE_REAL_MESHES") == "1":
            pytest.fail(f"REQUIRE_REAL_MESHES=1 but {p} is not there", pytrace=False)
        pytest.skip(f"{p} is not on this machine")
    return p


# ------------------------------------------------------------------------------------------------ building meshes
def write_stl(path: Path, verts: np.ndarray, tris: np.ndarray) -> Path:
    v = np.asarray(verts, dtype=np.float32)[np.asarray(tris)]
    n = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, ln, out=np.zeros_like(n), where=ln > 0).astype(np.float32)
    rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, v
    with open(path, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        f.write(rec.tobytes())
    return path


def cube(size: float = 20.0, at=(0.0, 0.0, 0.0)):
    """A closed cube standing on Z=0, wound outward."""
    s = size
    v = np.array([[0, 0, 0], [s, 0, 0], [s, s, 0], [0, s, 0], [0, 0, s], [s, 0, s], [s, s, s], [0, s, s]], float) + at
    t = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return v, t


def organic(subdivisions: int = 6, radius: float = 30.0):
    """A bumpy ball with a few hundred thousand triangles: smooth enough to be a valid solid, irregular enough that no
    two neighbouring triangles are alike, which is what a sculpted figure is and a cube is not. 6 -> 81,920 triangles,
    7 -> 327,680."""
    t = (1 + 5 ** 0.5) / 2
    v = np.array([[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
                  [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]], float)
    f = np.array([[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6],
                  [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10],
                  [8, 6, 7], [9, 8, 1]])
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    for _ in range(subdivisions):
        e = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
        uniq, inv = np.unique(e, axis=0, return_inverse=True)
        mid = v[uniq[:, 0]] + v[uniq[:, 1]]
        mid /= np.linalg.norm(mid, axis=1, keepdims=True)
        m = len(f)
        a, b, c = len(v) + inv[:m], len(v) + inv[m:2 * m], len(v) + inv[2 * m:]
        v = np.concatenate([v, mid])
        f = np.concatenate([np.stack([f[:, 0], a, c], 1), np.stack([f[:, 1], b, a], 1), np.stack([f[:, 2], c, b], 1),
                            np.stack([a, b, c], 1)])
    r = 1 + 0.12 * np.sin(5 * v[:, 0] + 2 * v[:, 1]) * np.cos(4 * v[:, 2]) + 0.05 * np.sin(13 * v[:, 1] - 7 * v[:, 2])
    v = v * (r * radius)[:, None]
    v[:, 2] -= v[:, 2].min()
    return v, f


# ------------------------------------------------------------------------------------------------ reading one back
def read_stl(path: Path):
    """-> (vertices, triangles) welded by exact position, from a binary STL."""
    data = Path(path).read_bytes()
    n = struct.unpack_from("<I", data, 80)[0]
    assert len(data) == 84 + 50 * n, "not a binary STL of the size it claims"
    rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), count=n, offset=84)
    pts = rec["v"].reshape(-1, 3)
    uniq, inv = np.unique(pts, axis=0, return_inverse=True)
    return uniq.astype(float), inv.reshape(-1, 3)


def solid_facts(path: Path) -> dict:
    """Closed? (every directed edge has its reverse: no hole, nothing facing the wrong way) Pinched? (an edge shared by more
    than two triangles, which some real models already have and which the cutter preserves) Which way round? How big?"""
    v, t = read_stl(path)
    d = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    key = np.minimum(d[:, 0], d[:, 1]) * len(v) + np.maximum(d[:, 0], d[:, 1])
    _, counts = np.unique(key, return_counts=True)
    fwd = d[:, 0] * len(v) + d[:, 1]
    rev = d[:, 1] * len(v) + d[:, 0]
    paired = np.isin(fwd, rev).all()
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    vol = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    return {"closed": bool(paired and (counts % 2 == 0).all()), "pinched": int((counts > 2).sum()), "volume": vol, "triangles": len(t),
            "min": v.min(axis=0), "max": v.max(axis=0)}
