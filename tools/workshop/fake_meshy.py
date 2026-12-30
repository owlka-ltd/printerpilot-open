"""A stand-in for Meshy (text to 3D), so "Describe it / make it from words" works in the made-up workshop with no real service.

The hub's `MeshyService` reaches Meshy through two module functions, `aiohttp_http` and `aiohttp_download` (the seams its own
tests replace). `install()` swaps both before the hub starts, and stores a made-up key in the workshop's in-memory store, so
the Make tab's Meshy screen is offered and a job runs end to end: submitted, in progress, succeeded, a small STL cube
downloaded into the Library and checked by the hub's real mesh check. Nothing leaves this Mac.

A description containing "fail" is answered FAILED, so the failure and "Try again" can be proved. Every call is appended to
`$OUT/meshy_calls.jsonl`, so a test can show the job came from here and not from meshy.ai.
"""
from __future__ import annotations

import json
import os
import struct
import time
from pathlib import Path
from typing import Any

KEY = "made-up-workshop-meshy-key"
_TASKS: dict[str, dict[str, Any]] = {}


def _log(kind: str, **kw: Any) -> None:
    out = os.environ.get("PP_WORKSHOP_OUT")
    if not out:
        return
    with (Path(out) / "meshy_calls.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "kind": kind, **kw}) + "\n")


def cube_stl(size: float = 20.0) -> bytes:
    """A closed 20 mm cube, binary STL: 12 triangles."""
    s = size
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
             (3, 0, 4), (3, 4, 7)]
    out = bytearray(b"made-up workshop meshy cube".ljust(80, b" "))
    out += struct.pack("<I", len(faces))
    for a, b, c in faces:
        out += struct.pack("<3f", 0.0, 0.0, 0.0)
        for i in (a, b, c):
            out += struct.pack("<3f", *map(float, v[i]))
        out += b"\0\0"
    return bytes(out)


async def fake_http(method: str, url: str, headers: dict, body: dict | None, timeout: float) -> tuple[int, Any, dict]:
    path = url.split("://", 1)[-1].split("/", 1)[-1]
    path = "/" + path
    _log("http", method=method, path=path, prompt=(body or {}).get("prompt"))
    if headers.get("Authorization") != f"Bearer {KEY}":
        return 401, {"message": "Invalid API key (made-up Meshy)."}, {}
    if method == "GET" and path == "/openapi/v1/balance":
        return 200, {"balance": 200}, {}
    if method == "POST" and path == "/openapi/v2/text-to-3d":
        tid = f"made-up-{len(_TASKS) + 1:04d}"
        prompt = str((body or {}).get("prompt") or "")
        _TASKS[tid] = {"prompt": prompt, "polls": 0}
        return 200, {"result": tid}, {}
    if method == "GET" and path.startswith("/openapi/v2/text-to-3d/"):
        tid = path.rsplit("/", 1)[-1]
        t = _TASKS.get(tid)
        if t is None:
            return 404, {"message": "No such task (made-up Meshy)."}, {}
        t["polls"] += 1
        if "fail" in t["prompt"].lower():
            return 200, {"id": tid, "status": "FAILED", "task_error": {"message": "The made-up Meshy could not make it."}}, {}
        if t["polls"] < 2:
            return 200, {"id": tid, "status": "IN_PROGRESS", "progress": 50}, {}
        return 200, {"id": tid, "status": "SUCCEEDED", "progress": 100, "consumed_credits": 5,
                     "model_urls": {"stl": f"https://made-up-meshy.invalid/{tid}.stl"}}, {}
    return 404, {"message": "Not a made-up Meshy route."}, {}


async def fake_download(url: str, dest: Path, max_bytes: int) -> None:
    _log("download", url=url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(cube_stl())


def install(shared_store: Any) -> None:
    from printerpilot_hub import meshy
    meshy.aiohttp_http = fake_http
    meshy.aiohttp_download = fake_download
    # The hub only offers Meshy when it already holds a key; the workshop's in-memory store holds a made-up one.
    shared_store.data[meshy.KEY_ACCOUNT] = {"key": KEY}
