"""The fast model reader: ``printerpilot-mesh`` (Rust, source in ``hub/mesh``), asked to do the heavy half of a 3D preview.

WHAT IT DOES: reads the meshes out of a 3MF, simplifies them and packs them, on every core. WHAT STAYS HERE, in
``preview3mf``: what the file MEANS (objects, components, colours, parts that are not printed, plates), how many triangles each
mesh may keep, and the wording of every refusal. The program hands back the XML around the meshes, so there is one reader of
that and it is the Python one.

A PROGRAM, NOT A PYTHON MODULE: it needs no build per Python version, a file that crashes it costs that file its speed and
nothing else, and its memory is not this process's. It is found the way the chat's safety check is (``chat_gate``).

WITHOUT IT, or when it says a file is not a shape it knows, or when it dies, ``Unusable`` is raised and the caller does the same
work in Python, which gives the same picture more slowly, and says so in the log.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Iterator

from . import hostos, paths

BINARY = "printerpilot-mesh"
ENV_BIN = "PRINTERPILOT_MESH_BIN"
PROTOCOL = 1             # the first thing the program says (PROTOCOL in hub/mesh/src/main.rs): bump both when what is asked changes


# How long one answer may take. The heaviest file allowed takes about 8 s for everything; this leaves room for a very busy
# machine, and still leaves Python most of the preview process's own limit (``measured.CHILD_TIMEOUT_S``, 900 s) to do the work.
ANSWER_TIMEOUT_S = 120.0


class Unusable(Exception):
    """This file cannot be read the fast way, and why."""


class TooMany(Exception):
    """More triangles than the caller allows (the caller words the refusal)."""


def find_binary() -> Path | None:
    """An explicit override (which is then the only place looked in), the app's ``bin/`` beside its bundled Python, then
    ``bin/`` in the hub's data folder."""
    name = BINARY + (".exe" if sys.platform == "win32" else "")
    override = os.environ.get(ENV_BIN)
    if override:
        places = [Path(override).expanduser()]
    else:
        places = [paths.data_dir() / "bin" / name]
        up = Path(sys.executable).resolve().parents
        depth = 1 if sys.platform == "win32" else 2          # <root>\python\python.exe, <root>/python/bin/python3
        if len(up) > depth:
            places.insert(0, up[depth] / "bin" / name)
    return next((p for p in places if p.is_file() and os.access(p, os.X_OK)), None)


def _where(path: Path, z: zipfile.ZipFile, info: zipfile.ZipInfo) -> dict[str, Any]:
    """Where an entry's bytes are in the file, which only its own header says for certain."""
    if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise Unusable("an entry is packed in a way it does not read")
    with open(path, "rb") as f:
        f.seek(info.header_offset)
        head = f.read(30)
    if len(head) != 30 or head[:4] != b"PK\x03\x04":
        raise Unusable("an entry is not where the zip says")
    name, extra = struct.unpack_from("<HH", head, 26)
    return {"start": info.header_offset + 30 + name + extra, "packed": info.compress_size, "size": info.file_size,
            "crc": info.CRC, "deflated": info.compress_type == zipfile.ZIP_DEFLATED}


class Engine:
    """One running program, which holds the meshes of the file it last read. Close it (or use ``with``)."""

    def __init__(self, binary: Path) -> None:
        self._timed_out = False
        try:
            # In this process's own group: whoever ends this process and what it started ends the program too.
            self._proc = hostos.popen([str(binary), "serve"], group=False, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except OSError as e:
            raise Unusable(f"it does not start ({e})") from None
        # An older program beside a newer hub (or the other way round) is not used, rather than misunderstood.
        assert self._proc.stdout
        with self._in_time():
            hello = self._proc.stdout.readline()
        if hello.strip() != b'{"protocol":%d}' % PROTOCOL:
            self.close()
            raise Unusable(self._late() or "it is not the version this hub uses, or does not run here")

    @contextmanager
    def _in_time(self) -> Iterator[None]:
        """Ends the program if what is inside takes longer than ``ANSWER_TIMEOUT_S``: its pipe then closes, so a read that was
        waiting for it returns."""
        def end() -> None:
            self._timed_out = True
            self._proc.kill()

        timer = threading.Timer(ANSWER_TIMEOUT_S, end)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()

    def _late(self) -> str:
        return f"no answer in {ANSWER_TIMEOUT_S:g} s" if self._timed_out else ""

    def __enter__(self) -> "Engine":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()                                        # it only reads: there is nothing for it to finish
        self._proc.communicate()
        hostos.release(self._proc)

    def ask(self, op: str, **what: Any) -> tuple[dict[str, Any], bytes]:
        assert self._proc.stdin and self._proc.stdout
        try:
            with self._in_time():
                self._proc.stdin.write(json.dumps({"op": op, **what}, separators=(",", ":")).encode() + b"\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline()
                said = json.loads(line) if line else None
                body = self._proc.stdout.read(said["payload"]) if said else b""
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Unusable(self._late() or f"it did not answer ({e})") from None
        if said is None or len(body) != said["payload"]:
            raise Unusable(self._late() or "it stopped in the middle")
        if said.get("too_many"):
            raise TooMany
        if "why" in said:
            raise Unusable(said["why"])
        return said, body

    def read(self, path: str | Path, z: zipfile.ZipFile, infos: list[zipfile.ZipInfo],
             limit: int) -> tuple[dict[str, Any], list[bytes]]:
        """Reads the meshes of these entries and keeps them. Returns what was found (``blocks``: each one's kind, count and
        the ``attrs`` its triangles use) and each entry's XML with ``<_bulk k="n"/>`` where block n was."""
        path = Path(path)
        said, body = self.ask("read", path=str(path), limit=limit, entries=[_where(path, z, i) for i in infos])
        rest, at = [], 0
        for n in said["rest"]:
            rest.append(body[at:at + n])
            at += n
        return said, rest
