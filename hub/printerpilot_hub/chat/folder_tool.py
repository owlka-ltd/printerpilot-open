"""Files in the customer's PrinterPilot folder, from the conversation: list, read, write, copy, move, make a folder.

The rule for it: read, write, move, organise; NEVER overwrite; copy before moving.

WHERE IT REACHES. Only ``paths.printerpilot_folder()`` (``~/Documents/PrinterPilot``) and what is inside it. Every path
the model gives is resolved (symlinks followed) and refused unless the result is the folder itself or inside it, so
``..``, an absolute path elsewhere, or a link pointing out of the folder all come back as a sentence, not a file.

WHY NOTHING HERE CARDS (the card bar): every action is reversible.
  * write    creates a NEW file only. The create is ``O_EXCL``, so an existing name is refused by the kernel, not by a
             check that could race. Nothing in the folder is ever replaced.
  * copy     never replaces either: a destination that exists is refused.
  * move     is COPY FIRST. The copy is made and its size checked, and only then is the original put in the Mac's
             Trash (falling back to the hub's holding folder, exactly as ``folder.delete`` does). So a move that fails
             half-way leaves the original where it was, and a move that succeeds leaves the original recoverable.
  * mkdir    makes an empty folder.
There is no delete tool. Tidying is moving; removing a file is the customer's swipe in the app, not a model's call.

THREAT MODEL: accidents -- a model naming the wrong file or a destination that already holds something. Not an
adversary: this does not try to stop a deliberate attempt to fill the disk, and it does not need to.

NO PRINTER IS REACHED. This module imports no driver and never reads ``ctx.executor``.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from typing import Any

from .. import paths, winshell
from ..safe_files import free_name
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

MAX_READ_BYTES = 200_000          # a text file larger than this is read in part, and the answer says so
MAX_WRITE_BYTES = 2_000_000
MAX_LIST = 300


class _Refused(Exception):
    pass


def _root() -> Path:
    return paths.printerpilot_folder().expanduser().resolve()


def _inside(raw: Any, *, must_exist: bool) -> Path:
    """Resolve a path the model gave into one inside the folder, or raise _Refused with a sentence it can act on."""
    if raw is None or raw == "":
        raw = "."
    if not isinstance(raw, str):
        raise _Refused("A path must be text, relative to the PrinterPilot folder.")
    root = _root()
    p = Path(raw).expanduser()
    target = (p if p.is_absolute() else root / p).resolve()
    if target != root and root not in target.parents:
        raise _Refused(f"{raw!r} is outside the PrinterPilot folder ({root}). I can only work with files inside it.")
    if must_exist and not target.exists():
        raise _Refused(f"There is nothing called {raw!r} in the PrinterPilot folder. List the folder to see what is there.")
    return target


def _rel(p: Path) -> str:
    root = _root()
    return "." if p == root else str(p.relative_to(root))


def _list(raw: Any) -> ChatToolResult:
    d = _inside(raw, must_exist=True)
    if not d.is_dir():
        raise _Refused(f"{_rel(d)} is a file, not a folder. Use read_folder_file to read it.")
    items = []
    for c in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if c.name.startswith("."):
            continue
        try:
            st = c.stat()
        except OSError:
            continue
        items.append({"name": c.name, "path": _rel(c), "kind": "folder" if c.is_dir() else "file",
                      "size_bytes": None if c.is_dir() else st.st_size, "modified": int(st.st_mtime)})
        if len(items) >= MAX_LIST:
            break
    more = " (only the first entries are shown)" if len(items) >= MAX_LIST else ""
    return ChatToolResult(True, f"{len(items)} item(s) in {_rel(d)}{more}.", {"folder": _rel(d), "items": items})


def _read(raw: Any) -> ChatToolResult:
    f = _inside(raw, must_exist=True)
    if not f.is_file():
        raise _Refused(f"{_rel(f)} is a folder. Use list_folder to see inside it.")
    with f.open("rb") as fh:
        blob = fh.read(MAX_READ_BYTES + 1)
    if b"\x00" in blob[:8192]:
        raise _Refused(f"{_rel(f)} is a binary file (a model or an image), so it cannot be read as text. Use the "
                       f"Library, slicing or design tools for models.")
    cut = len(blob) > MAX_READ_BYTES
    text = blob[:MAX_READ_BYTES].decode("utf-8", errors="replace")
    return ChatToolResult(True, f"Read {_rel(f)}" + (" (the start of it; the file is longer)." if cut else "."),
                          {"path": _rel(f), "text": text, "truncated": cut})


def _write(raw: Any, text: Any) -> ChatToolResult:
    if not isinstance(text, str):
        raise _Refused("text is required: the contents of the new file.")
    data = text.encode("utf-8")
    if len(data) > MAX_WRITE_BYTES:
        raise _Refused(f"That is {len(data)} bytes; a file written from chat is limited to {MAX_WRITE_BYTES}.")
    f = _inside(raw, must_exist=False)
    if f == _root():
        raise _Refused("Give the new file a name.")
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)    # the kernel refuses an existing name
    except FileExistsError:
        raise _Refused(f"{_rel(f)} already exists, and I never overwrite a file. Pick a new name.") from None
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return ChatToolResult(True, f"Wrote a new file, {_rel(f)} ({len(data)} bytes). Nothing was overwritten.",
                          {"path": _rel(f), "size_bytes": len(data)})


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(x.stat().st_size for x in p.rglob("*") if x.is_file())


def _copy_into_place(src: Path, dst: Path) -> None:
    if dst.exists():
        raise _Refused(f"{_rel(dst)} already exists, and I never overwrite. Pick a different destination.")
    if dst == src or src in dst.parents:
        raise _Refused("A folder cannot be copied or moved into itself.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
    if _size(dst) != _size(src):
        raise _Refused(f"The copy at {_rel(dst)} is not the same size as {_rel(src)}, so I stopped. The original is "
                       f"untouched; the partial copy is at {_rel(dst)}.")


def _destination(src: Path, raw_dst: Any) -> Path:
    dst = _inside(raw_dst, must_exist=False)
    return dst / src.name if dst.is_dir() else dst


def _copy(raw_src: Any, raw_dst: Any) -> ChatToolResult:
    src = _inside(raw_src, must_exist=True)
    if src == _root():
        raise _Refused("The whole PrinterPilot folder cannot be copied into itself.")
    dst = _destination(src, raw_dst)
    _copy_into_place(src, dst)
    return ChatToolResult(True, f"Copied {_rel(src)} to {_rel(dst)}. The original is unchanged.",
                          {"from": _rel(src), "to": _rel(dst)})


def _to_trash(src: Path) -> tuple[Path, str]:
    """The original of a move, after its copy is safe: to the Mac's Trash, else the hub's holding folder. Never unlinked."""
    last: Exception | None = None
    if winshell.use_recycle_bin():
        try:
            winshell.send_to_recycle_bin(src)
        except winshell.RecycleBinUnavailable as e:
            raise _Refused(f"The copy was made, but the original could not be put in the Recycle Bin, so it is still where it "
                           f"was too. Nothing was lost. {e.reason}") from None
        return src, "recycle"
    for folder, kind in ((paths.trash_dir(), "trash"), (paths.deleted_holding_dir(), "held")):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            spot = free_name(folder, src.name)
            if spot is None:
                continue
            shutil.move(str(src), str(spot))
            return spot, kind
        except OSError as e:
            last = e
    raise _Refused(f"The copy was made, but the original could not be put in the Trash ({type(last).__name__ if last else 'no free name'}), "
                   "so it is still where it was too. Nothing was lost.")


def _move(raw_src: Any, raw_dst: Any) -> ChatToolResult:
    src = _inside(raw_src, must_exist=True)
    if src == _root():
        raise _Refused("The PrinterPilot folder itself cannot be moved.")
    dst = _destination(src, raw_dst)
    _copy_into_place(src, dst)                       # COPY FIRST: the original is touched only once this succeeded
    where, kind = _to_trash(src)
    said = "your Mac's Trash" if kind == "trash" else "the Recycle Bin" if kind == "recycle" else f"{where.parent}"
    return ChatToolResult(True, f"Moved {_rel(src)} to {_rel(dst)}. It was copied first, and the original went to "
                                f"{said} rather than being deleted, so it can be dragged back.",
                          {"from": _rel(src), "to": _rel(dst), "original_now_at": str(where) if kind != "recycle" else "Recycle Bin"})


def _mkdir(raw: Any) -> ChatToolResult:
    d = _inside(raw, must_exist=False)
    if d.exists():
        return ChatToolResult(True, f"{_rel(d)} already exists.", {"path": _rel(d), "created": False})
    d.mkdir(parents=True)
    return ChatToolResult(True, f"Made the folder {_rel(d)}.", {"path": _rel(d), "created": True})


def _wrap(fn):
    async def run(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
        try:
            return await asyncio.to_thread(fn, args)
        except _Refused as e:
            return ChatToolResult(False, str(e))
        except OSError as e:
            return ChatToolResult(False, f"The Mac refused that ({type(e).__name__}: {e.strerror or e}). Nothing was "
                                         f"overwritten.")
    return run


_P = {"type": "string"}
LIST_FOLDER = ChatTool(
    "list_folder",
    "List what is in the customer's PrinterPilot folder (~/Documents/PrinterPilot), or a folder inside it. Paths are "
    "relative to that folder; leave path empty for the top.",
    {"type": "object", "properties": {"path": _P}}, _wrap(lambda a: _list(a.get("path"))))
READ_FOLDER_FILE = ChatTool(
    "read_folder_file",
    "Read a text file in the PrinterPilot folder (notes, G-code, settings, a README). Binary files such as models are "
    "refused.",
    {"type": "object", "properties": {"path": _P}, "required": ["path"]}, _wrap(lambda a: _read(a.get("path"))))
WRITE_FOLDER_FILE = ChatTool(
    "write_folder_file",
    "Create a NEW text file in the PrinterPilot folder. It never overwrites: if the name is taken it says so and you "
    "pick another name. Folders in the path are made as needed.",
    {"type": "object", "properties": {"path": _P, "text": _P}, "required": ["path", "text"]},
    _wrap(lambda a: _write(a.get("path"), a.get("text"))))
COPY_IN_FOLDER = ChatTool(
    "copy_in_folder",
    "Copy a file or folder to another place inside the PrinterPilot folder. A destination that is a folder keeps the "
    "name. It never overwrites.",
    {"type": "object", "properties": {"source": _P, "destination": _P}, "required": ["source", "destination"]},
    _wrap(lambda a: _copy(a.get("source"), a.get("destination"))))
MOVE_IN_FOLDER = ChatTool(
    "move_in_folder",
    "Move or rename a file or folder inside the PrinterPilot folder, to organise it. It copies first and only then "
    "puts the original in the Mac's Trash, so nothing is lost; it never overwrites.",
    {"type": "object", "properties": {"source": _P, "destination": _P}, "required": ["source", "destination"]},
    _wrap(lambda a: _move(a.get("source"), a.get("destination"))))
MAKE_FOLDER = ChatTool(
    "make_folder",
    "Make a new folder inside the PrinterPilot folder, to organise files into.",
    {"type": "object", "properties": {"path": _P}, "required": ["path"]}, _wrap(lambda a: _mkdir(a.get("path"))))

for _t in (LIST_FOLDER, READ_FOLDER_FILE, WRITE_FOLDER_FILE, COPY_IN_FOLDER, MOVE_IN_FOLDER, MAKE_FOLDER):
    register(_t)
