"""A photo or file sent from a phone into a chat tab: stored per conversation, uploaded in chunks.

Moved from PrinterPilot's chat (``printerpilot_hub/chat/attachments.py``, whose docstring has the full reasoning: chunked
base64 JSON so the same route works through PrinterPilot's relay, 384 KB chunks, swept when unfinished). ANY file is taken
(``label`` says what it is), up to 4 GB and the Mac's free space; the agent gets it by path with ``how_to_open``
(``agent_file``). Shared so another app's chat takes a photo exactly as PrinterPilot's does. The product names the folder:
``AttachmentStore(base)``, or a subclass's ``default_root()``.

THREAT MODEL: accidents (a huge file, a full disk, a retried request), not a hostile phone.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any


MB = 1024 * 1024
GB = 1024 * MB
# ANY FILE, ANY SIZE THE MAC CAN HOLD (and earlier, "longer videos must be sendable", "handle the load, don't reduce it"). The real
# limit is the Mac's free space (MIN_FREE_BYTES, checked at `begin`); this number only stops a nonsense declared size. It was 8 MB,
# pictures and text only, which refused a PDF, an STL, a Word file or anyone's video.
MAX_ATTACHMENT_BYTES = 4 * GB          # the most one file may be. Enforced at `begin` (declared) and while chunks arrive.
MAX_VIDEO_BYTES = MAX_ATTACHMENT_BYTES # a video is a file like any other now (was 200 MB, the owner's only)
CHUNK_BYTES = 384 * 1024               # the most raw bytes one chunk may carry. See the module docstring for the arithmetic.
MAX_ATTACHMENTS_PER_THREAD = 1000     # per conversation (was 8; another app already raised its own to 1000)
MIN_FREE_BYTES = 1024 * MB             # never write if it would leave the Mac with less than this free
PARTIAL_TTL_S = 3600.0                 # an upload nobody finished is swept after this
MAX_NAME = 120
MAX_TEXT_BYTES = 200_000               # how much of a text file the assistant is handed
MAX_SHOWN_BYTES = 25 * MB              # the most one file the ASSISTANT shows the person may be (``add_shown``)
SHOWN = "shown"                        # the ``source`` of a file the assistant showed (``mcp.show_file``)
_NOT_THE_PERSONS = ("devd", SHOWN)     # sources that do not count against the person's MAX_ATTACHMENTS_PER_THREAD

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
IMAGE_MAGIC = ((b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF87a", "gif"), (b"GIF89a", "gif"))
HEIF_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1", b"avif")   # ISO BMFF that is a PICTURE (an iPhone photo)
MODEL_EXTENSIONS = (".stl", ".3mf", ".obj", ".step", ".stp", ".amf", ".ply", ".f3d", ".scad")


class AttachmentError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def limit_words() -> str:
    return f"{MAX_ATTACHMENT_BYTES // GB} GB" if MAX_ATTACHMENT_BYTES >= GB else f"{MAX_ATTACHMENT_BYTES // MB} MB"


def too_big_words(size: int) -> str:
    big = f"{size / GB:.1f} GB" if size >= GB else f"{size / MB:.1f} MB"
    return (f"That is {big}. The most I can take from your phone in one file is {limit_words()}, "
            f"so a smaller file is needed.")


def _clean_name(raw: Any) -> str:
    name = raw if isinstance(raw, str) else ""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if c.isprintable()).strip().lstrip(".")
    return name[:MAX_NAME] or "attachment"


def sniff(head: bytes, allow_video: bool = False) -> str | None:
    """'image' | 'text' | 'video' | None. Decided from the bytes, not the name or the type the phone claimed.
    'video' (ISO BMFF: mp4/mov/m4v, or Matroska) only when `allow_video`: the owner sending a video to
    PrinterPilot's developer. Nobody else's upload can be a video."""
    if allow_video and (head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide") or head[:4] == b"\x1aE\xdf\xa3"):
        return "video"
    for magic, _kind in IMAGE_MAGIC:
        if head.startswith(magic):
            return "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image"
    if b"\x00" in head:
        return None
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start < len(head) - 4:       # a multi-byte character cut by the end of the sample is fine
            return None
    return "text"


def label(head: bytes, name: str = "") -> str:
    """What a file the phone sent IS, for the agent and the phone: 'image' | 'video' | 'pdf' | 'model' | 'text' | 'file'.
    Never a refusal: ANY file is taken. Decided from the bytes, and from the name only for 3D models (an STL may be
    text and a 3MF is a zip). 'image' is what the agent can look at as a picture."""
    low = str(name or "").lower()
    if low.endswith(MODEL_EXTENSIONS):
        return "model"
    if head[4:8] == b"ftyp" and head[8:12] in HEIF_BRANDS:
        return "image"
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide") or head[:4] == b"\x1aE\xdf\xa3":
        return "video"
    if head.startswith(b"%PDF"):
        return "pdf"
    if any(head.startswith(m) for m, _k in IMAGE_MAGIC) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        return "image"
    if b"\x00" in head:
        return "file"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start < len(head) - 4:
            return "file"
    return "text"


def how_to_open(kind: str, path: Path | str) -> str:
    """One sentence telling the agent how to look at a file the person sent, by its kind. The agent is a Claude Code
    session on this Mac: Read opens pictures, PDFs and text; the shell does the rest (ffmpeg is installed)."""
    p = str(path)
    if kind == "image":
        extra = (f" If Read cannot show it (an iPhone HEIC photo), convert it first: `sips -s format jpeg '{p}' --out "
                 f"'{p}.jpg'`, then Read that." if p.lower().endswith((".heic", ".heif", ".avif")) else "")
        return "A picture: open it with the Read tool to see it." + extra
    if kind == "pdf":
        return "A PDF: open it with the Read tool (for a long one, pass pages, e.g. \"1-10\", and read on)."
    if kind == "text":
        return "Text: open it with the Read tool."
    if kind == "video":
        frames = f"{p}-frames"
        return (f"A video. To see it, pull out frames: `mkdir -p '{frames}' && ffmpeg -i '{p}' -vf fps=1,scale=1024:-2 "
                f"'{frames}/frame-%03d.jpg'`, then open those frames with the Read tool. A long video: a lower fps.")
    if kind == "model":
        return ("A 3D model file. Do not Read it as text. Use it by this path with the app's own model tools where there "
                "are some, or look inside with the shell (a 3MF is a zip: `unzip -l`).")
    return (f"Some other kind of file. Find out what it is first: `file '{p}'`. A Word file: `textutil -convert txt "
            f"-stdout '{p}'`; a zip: `unzip -l`; a spreadsheet: convert or read it with Python. Never guess from the name.")


def _meta_source(meta_file: Path) -> str | None:
    """Who filed an attachment ("devd" for devd's pictures). A damaged or unreadable meta file counts as the
    customer's (None): one bad file must never stop every upload in the conversation (review of #210)."""
    try:
        d = json.loads(meta_file.read_text())
    except (OSError, ValueError):
        return None
    return d.get("source") if isinstance(d, dict) else None


class AttachmentStore:
    promise = "Your photo or file stays on this Mac."      # what the app shows under an upload; a product sets its own

    def __init__(self, base: Path | None = None, clock=time.time, free_bytes=None):
        self._base = base
        self._clock = clock
        self._free = free_bytes

    @property
    def base(self) -> Path:
        return self._base or self.default_root()

    def default_root(self) -> Path:
        raise ValueError("AttachmentStore needs a folder: pass base, or subclass and give default_root()")

    def _dir(self, thread_id: str) -> Path:
        if not isinstance(thread_id, str) or not _ID.match(thread_id):
            raise AttachmentError(404, "That conversation is no longer on this hub.", "Start a new one.")
        return self.base / thread_id

    def _meta_path(self, thread_id: str, aid: str) -> Path:
        if not isinstance(aid, str) or not _ID.match(aid):
            raise AttachmentError(404, "That attachment is not on this hub.", "Attach it again.")
        return self._dir(thread_id) / f"{aid}.json"

    def _read(self, thread_id: str, aid: str) -> dict:
        try:
            return json.loads(self._meta_path(thread_id, aid).read_text())
        except (OSError, ValueError):
            raise AttachmentError(404, "That attachment is not on this hub.", "Attach it again.") from None

    def _write(self, thread_id: str, aid: str, meta: dict) -> None:
        p = self._meta_path(thread_id, aid)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta))
        tmp.replace(p)

    def _free_now(self, where: Path) -> int:
        if self._free is not None:
            return self._free()
        probe = where
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        return shutil.disk_usage(probe).free

    # ---- sweeping --------------------------------------------------------------------------------
    def sweep(self, live_threads: set[str] | None = None) -> None:
        """Remove uploads nobody finished, and folders of conversations that no longer exist."""
        base = self.base
        if not base.is_dir():
            return
        now = self._clock()
        for d in base.iterdir():
            if not d.is_dir():
                continue
            if live_threads is not None and d.name not in live_threads:
                shutil.rmtree(d, ignore_errors=True)
                continue
            for m in d.glob("*.json"):
                try:
                    meta = json.loads(m.read_text())
                except (OSError, ValueError):
                    continue
                if meta.get("state") == "uploading" and now - meta.get("started", now) > PARTIAL_TTL_S:
                    for f in (m, d / f"{m.stem}.part"):
                        f.unlink(missing_ok=True)

    def delete_thread(self, thread_id: str) -> None:
        try:
            shutil.rmtree(self._dir(thread_id), ignore_errors=True)
        except AttachmentError:
            pass

    # ---- the three steps -------------------------------------------------------------------------
    def begin(self, thread_id: str, name: Any, size: Any, allow_video: bool = False) -> dict:
        """Any file, from anyone, up to MAX_ATTACHMENT_BYTES and the Mac's free space. `allow_video` is kept for callers
        that still pass it; everyone may send a video, and every kind has the same limit."""
        limit = MAX_ATTACHMENT_BYTES
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise AttachmentError(422, "I need to know how big the file is.", "Send size_bytes as a whole number.")
        if size > limit:
            raise AttachmentError(413, too_big_words(size), "Choose a smaller file.")
        d = self._dir(thread_id)
        d.mkdir(parents=True, exist_ok=True)
        held = [m for m in d.glob("*.json") if _meta_source(m) not in _NOT_THE_PERSONS]
        if len(held) >= MAX_ATTACHMENTS_PER_THREAD:
            raise AttachmentError(422, f"This conversation already has {MAX_ATTACHMENTS_PER_THREAD} attachments.",
                                  "Start a new conversation for more.")
        if self._free_now(d) - size < MIN_FREE_BYTES:
            raise AttachmentError(507, "There is not enough free space on your Mac to take that file.",
                                  "Free some space on the Mac running the hub and try again.")
        aid = secrets.token_urlsafe(9)
        meta = {"id": aid, "name": _clean_name(name), "size_bytes": size, "received": 0, "chunks": 0,
                "state": "uploading", "started": self._clock(), "allow_video": bool(allow_video)}
        (d / f"{aid}.part").write_bytes(b"")
        self._write(thread_id, aid, meta)
        return {"attachment_id": aid, "chunk_bytes": CHUNK_BYTES, "max_bytes": limit,
                "name": meta["name"], "promise": self.promise}

    def add_chunk(self, thread_id: str, aid: str, index: Any, data_b64: Any) -> dict:
        meta = self._read(thread_id, aid)
        if meta["state"] != "uploading":
            raise AttachmentError(409, "That attachment is already complete.", "")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise AttachmentError(422, "index must be a whole number, 0 or more.", "")
        if index < meta["chunks"]:
            return {"received_bytes": meta["received"], "repeat": True}        # a retried request: already have it
        if index > meta["chunks"]:
            raise AttachmentError(409, "A piece of the file went missing on the way.",
                                  f"Send piece {meta['chunks']} next.")
        if not isinstance(data_b64, str):
            raise AttachmentError(422, "data_b64 is required.", "")
        if len(data_b64) > CHUNK_BYTES * 4 // 3 + 16:
            raise AttachmentError(413, f"A piece may carry at most {CHUNK_BYTES // 1024} KB.", "Send smaller pieces.")
        try:
            raw = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError):
            raise AttachmentError(422, "That piece was not valid base64.", "") from None
        if not raw or len(raw) > CHUNK_BYTES:
            raise AttachmentError(413, f"A piece may carry at most {CHUNK_BYTES // 1024} KB.", "Send smaller pieces.")
        if meta["received"] + len(raw) > meta["size_bytes"]:
            raise AttachmentError(413, "More bytes arrived than the size you declared.", "Start the upload again.")
        with (self._dir(thread_id) / f"{aid}.part").open("ab") as fh:
            fh.write(raw)
        meta["received"] += len(raw)
        meta["chunks"] += 1
        self._write(thread_id, aid, meta)
        return {"received_bytes": meta["received"]}

    def complete(self, thread_id: str, aid: str) -> dict:
        meta = self._read(thread_id, aid)
        d = self._dir(thread_id)
        part = d / f"{aid}.part"
        if meta["state"] == "ready":
            return self.describe(thread_id, aid)
        if meta["received"] != meta["size_bytes"]:
            raise AttachmentError(409, f"Only {meta['received']} of {meta['size_bytes']} bytes arrived.",
                                  "Attach it again.")
        with part.open("rb") as fh:
            head = fh.read(8192)
        kind = label(head, meta["name"])                 # any file is taken; this only says what it is
        part.replace(d / f"{aid}.bin")
        meta.update(state="ready", kind=kind)
        self._write(thread_id, aid, meta)
        return self.describe(thread_id, aid)

    # ---- reading ---------------------------------------------------------------------------------
    def describe(self, thread_id: str, aid: str) -> dict:
        m = self._read(thread_id, aid)
        if m["state"] != "ready":
            raise AttachmentError(409, "That attachment has not finished uploading.", "Attach it again.")
        return {"attachment_id": aid, "name": m["name"], "kind": m["kind"], "size_bytes": m["size_bytes"],
                "promise": self.promise}

    def add_file(self, thread_id: str, src: Path, name: Any, source: str = "devd") -> dict:
        """File a picture from THIS Mac into a conversation (devd's screenshots of the simulator on the user's real
        printers). Images only. Does not count against the customer's MAX_ATTACHMENTS_PER_THREAD."""
        src = Path(src)
        size = src.stat().st_size
        if size <= 0 or size > MAX_ATTACHMENT_BYTES:
            raise AttachmentError(413, "That picture is too big to attach.", "")
        with src.open("rb") as fh:
            head = fh.read(8192)
        if sniff(head) != "image":
            raise AttachmentError(415, "Only a picture can be attached to a message.", "")
        d = self._dir(thread_id)
        d.mkdir(parents=True, exist_ok=True)
        aid = secrets.token_urlsafe(9)
        (d / f"{aid}.bin").write_bytes(src.read_bytes())
        meta = {"id": aid, "name": _clean_name(name), "size_bytes": size, "received": size, "chunks": 1,
                "state": "ready", "kind": "image", "started": self._clock(), "source": source}
        self._write(thread_id, aid, meta)
        return {"attachment_id": aid, "name": meta["name"], "kind": "image"}

    def add_shown(self, thread_id: str, src: Path, name: Any = None) -> dict:
        """File a picture or file the ASSISTANT chose to show the person (``mcp.show_file``): a render, a PDF, a plate
        preview. ANY kind of file, up to MAX_SHOWN_BYTES, copied (the original stays where it is). ``kind`` is 'image'
        when the bytes are a picture (the phone draws it inline), else 'file' (a tile that opens in QuickLook). Does not
        count against the person's MAX_ATTACHMENTS_PER_THREAD. Raises AttachmentError with plain words."""
        src = Path(src)
        if not src.is_file():
            raise AttachmentError(404, f"There is no file at {src}.", "Pass the full path of a file that exists.")
        size = src.stat().st_size
        if size <= 0:
            raise AttachmentError(422, f"{src.name} is empty.", "Show a file with something in it.")
        if size > MAX_SHOWN_BYTES:
            raise AttachmentError(413, f"{src.name} is {size / MB:.1f} MB; the most I can show on the phone is "
                                       f"{MAX_SHOWN_BYTES // MB} MB.", "Make a smaller version (a PNG or a PDF) and show that.")
        d = self._dir(thread_id)
        d.mkdir(parents=True, exist_ok=True)
        if self._free_now(d) - size < MIN_FREE_BYTES:
            raise AttachmentError(507, "There is not enough free space on the Mac to keep a copy for the phone.", "")
        with src.open("rb") as fh:
            head = fh.read(8192)
        kind = "image" if sniff(head) == "image" else "file"
        aid = secrets.token_urlsafe(9)
        tmp = d / f"{aid}.part"
        try:
            shutil.copyfile(src, tmp)
            tmp.replace(d / f"{aid}.bin")
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
        meta = {"id": aid, "name": _clean_name(name or src.name), "size_bytes": size, "received": size, "chunks": 1,
                "state": "ready", "kind": kind, "started": self._clock(), "source": SHOWN}
        self._write(thread_id, aid, meta)
        return {"attachment_id": aid, "name": meta["name"], "kind": kind, "size_bytes": size}

    def read_chunk(self, thread_id: str, aid: str, offset: Any, length: Any) -> dict:
        """One piece of a READY attachment, base64, for a client that cannot take it in one response (the relay). Any
        kind: a picture, a file the assistant showed (a PDF), a video, a text file. The route has already checked the
        conversation is the caller's; everything here is something that conversation's phone sent or was shown."""
        info = self.describe(thread_id, aid)
        try:
            off = max(0, int(offset or 0))
            ln = min(max(1, int(length or CHUNK_BYTES)), CHUNK_BYTES)
        except (TypeError, ValueError):
            raise AttachmentError(422, "offset and length must be whole numbers.", "") from None
        with (self._dir(thread_id) / f"{aid}.bin").open("rb") as fh:
            fh.seek(off)
            raw = fh.read(ln)
        size = info["size_bytes"]
        return {"attachment_id": aid, "name": info["name"], "kind": info["kind"], "size_bytes": size, "offset": off,
                "length": len(raw), "data_b64": base64.b64encode(raw).decode(), "done": off + len(raw) >= size}

    def path_of(self, thread_id: str, aid: str) -> tuple[Path, str]:
        """(file on disk, the name it was sent with), for a READY attachment. Used by the developer tools to hand
        a screenshot to devd, which copies it; nothing else should write to this path."""
        info = self.describe(thread_id, aid)
        return self._dir(thread_id) / f"{aid}.bin", str(info["name"])

    def named_path(self, thread_id: str, aid: str) -> Path:
        """The file under its OWN name (``<aid>.files/<name>``, a hard link to the stored ``.bin``), so the agent's Read
        tool knows a PDF or a PNG by its extension and the agent sees what the person called it. Made on first use; the
        stored ``.bin`` if a link cannot be made."""
        info = self.describe(thread_id, aid)
        d = self._dir(thread_id)
        stored = d / f"{aid}.bin"
        folder = d / f"{aid}.files"
        target = folder / _clean_name(info["name"])
        if target.exists():
            return target
        try:
            folder.mkdir(exist_ok=True)
            os.link(stored, target)
            return target
        except OSError:
            return stored

    def agent_file(self, thread_id: str, aid: str) -> dict:
        """What the AGENT is told about a file the person sent: id, name, kind, size, its path on this Mac under its own
        name, and how to open it (``how_to_open``). Products put this on the message they hand the session."""
        info = self.describe(thread_id, aid)
        p = self.named_path(thread_id, aid)
        return {"attachment_id": aid, "name": info["name"], "kind": info["kind"], "size_bytes": info["size_bytes"],
                "path": str(p), "how_to_open": how_to_open(info["kind"], p)}

    def read_bytes(self, thread_id: str, aid: str, limit: int | None = None) -> tuple[dict, bytes]:
        info = self.describe(thread_id, aid)
        with (self._dir(thread_id) / f"{aid}.bin").open("rb") as fh:
            return info, fh.read() if limit is None else fh.read(limit)
