"""Read the members at the FRONT of a zip (a 3MF) from a stream, and stop.

WHY (measured on a Bambu A1). The job the A1 was printing was a 39,177,822-byte 3MF. Downloading it over the printer's FTPS
took 530 seconds while it printed; the recorder allows 90, so every attempt to read the model's title and plate picture timed
out, three tries were spent, and the phone showed "Unnamed model" and a camera frame. The A1's file server cannot seek (``REST``
answers 502), so the central directory at the END of the zip is out of reach without reading everything. But Bambu Studio writes
the members we want at the START: in that file ``Metadata/plate_1.png`` began at byte 286 and ``3D/3dmodel.model`` (which carries
the ``Title``) at byte 276,930, while the 134 MB plate G-code filled the middle. So: walk the local file headers from byte 0,
keep the wanted members, stop when we have them, and close the transfer. 280 KB instead of 39 MB.

THE FORMAT DETAIL THAT MAKES THIS MORE THAN A FEW LINES. Bambu writes every member with general-purpose flag bit 3 set
("sizes in a data descriptor AFTER the data"), so the local header says size 0. A deflated member ends where the deflate
stream ends (``zlib`` reports that). A STORED member (the PNGs are stored) has no end marker of its own, so its end is
the data descriptor signature ``PK\\x07\\x08`` followed by a CRC and a length that both match the bytes before it; a
match on all three is the end, a coincidental ``PK\\x07\\x08`` inside a PNG fails the CRC and the scan continues.

THREAT MODEL: ordinary files from a slicer, truncated transfers and printers that hang up. Every read is bounded
(``limit`` bytes in all, ``member_cap`` per member); anything unexpected ends the walk with whatever was already found.
It does not try to resist a deliberately malformed archive beyond those bounds.
"""
from __future__ import annotations

import struct
import zlib
from typing import Callable

_LOCAL = 0x04034B50
_DESCRIPTOR = b"PK\x07\x08"
_HEADER = struct.Struct("<IHHHHHIIIHH")


class _Stream:
    """A pull reader over ``recv(n)`` with a hard cap on the total bytes taken from the source."""

    def __init__(self, recv: Callable[[int], bytes], limit: int):
        self._recv, self.left, self.buf, self.eof = recv, limit, bytearray(), False

    def fill(self, n: int = 65536) -> bool:
        """Pull up to ``n`` more bytes into the buffer. False at end of stream or at the cap."""
        if self.eof or self.left <= 0:
            self.eof = True
            return False
        chunk = self._recv(min(n, self.left))
        if not chunk:
            self.eof = True
            return False
        self.left -= len(chunk)
        self.buf += chunk
        return True

    def take(self, n: int) -> bytes | None:
        while len(self.buf) < n:
            if not self.fill(max(65536, n - len(self.buf))):
                return None
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


def _deflated(s: _Stream, cap: int) -> bytes | None:
    """The inflated member, leaving the stream positioned just after its compressed data."""
    d = zlib.decompressobj(-15)
    out = bytearray()
    while True:
        if not s.buf and not s.fill():
            return None
        data = bytes(s.buf)
        s.buf.clear()
        out += d.decompress(data, max(1, cap + 1 - len(out)))
        if len(out) > cap:
            return None
        if d.eof:
            s.buf[:0] = d.unused_data            # what followed the deflate stream: the descriptor and the next header
            return bytes(out)
        if d.unconsumed_tail:
            return None                          # it hit the output cap with input left over: too big


def _stored(s: _Stream, cap: int) -> bytes | None:
    """A stored member whose length is only in the descriptor that follows it (flag bit 3)."""
    start = 0
    while True:
        i = s.buf.find(_DESCRIPTOR, start)
        while i >= 0:
            if len(s.buf) < i + 16 and not s.fill():
                return None
            if len(s.buf) >= i + 16:
                crc, csize = struct.unpack_from("<II", s.buf, i + 4)
                if csize == i and zlib.crc32(s.buf[:i]) & 0xFFFFFFFF == crc:
                    data = bytes(s.buf[:i])
                    del s.buf[:i]
                    return data
            i = s.buf.find(_DESCRIPTOR, i + 1)
        if len(s.buf) > cap + 16:
            return None
        start = max(0, len(s.buf) - 3)
        if not s.fill():
            return None


def _skip_descriptor(s: _Stream) -> None:
    if s.buf[:4] == _DESCRIPTOR or (len(s.buf) < 4 and s.fill() and s.buf[:4] == _DESCRIPTOR):
        s.take(16)
    else:
        s.take(12)


def read_head(recv: Callable[[int], bytes], want: Callable[[str], bool], done: Callable[[dict[str, bytes]], bool], *,
              limit: int = 16 * 1024 * 1024, member_cap: int = 8 * 1024 * 1024) -> dict[str, bytes]:
    """The wanted members found at the front of a zip, read from ``recv`` until ``done(found)`` or ``limit`` bytes.

    Never raises for a bad or truncated archive: it returns what it had. A member that is not wanted is read through
    and dropped (``[Content_Types].xml`` comes first and is a few hundred bytes); one bigger than ``member_cap``, or a
    ``.gcode`` member, ends the walk, because finding its end means reading it and the plate G-code is 100+ MB."""
    s = _Stream(recv, limit)
    found: dict[str, bytes] = {}
    try:
        while not done(found):
            head = s.take(_HEADER.size)
            if head is None:
                break
            sig, _ver, flags, method, _t, _d, crc, csize, _usize, nlen, xlen = _HEADER.unpack(head)
            if sig != _LOCAL:
                break                                   # the central directory: no more members
            raw = s.take(nlen + xlen)
            if raw is None:
                break
            name = raw[:nlen].decode("utf-8" if flags & 0x800 else "cp437", "replace")
            wanted = want(name)
            if not (flags & 0x08) or csize:             # the header states the size: read it or step over it
                if csize > member_cap and not wanted:
                    break                               # stepping over it means reading it all; nothing we need is worth that
                data = s.take(csize)
                if data is None:
                    break
                if wanted and csize <= member_cap:
                    if method == 8:
                        try:
                            data = zlib.decompress(data, -15)
                        except zlib.error:
                            break
                    elif method != 0:
                        break
                    found[name] = data
                if flags & 0x08:
                    _skip_descriptor(s)
                continue
            if not wanted and name.lower().endswith(".gcode"):
                break                                   # the plate G-code: 100+ MB, never worth reading through
            if method == 8:
                data = _deflated(s, member_cap)
            elif method == 0:
                data = _stored(s, member_cap)
            else:
                break
            if data is None:
                break                                   # over the per-member cap, or the stream ended inside it
            if wanted:
                found[name] = data
            _skip_descriptor(s)
    except (struct.error, zlib.error, OSError, EOFError):
        pass
    return found
