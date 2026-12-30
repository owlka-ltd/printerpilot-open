"""A small RTSP client that reads H.264 from an IP camera, in the hub's own process.

WHY THE HUB TALKS RTSP ITSELF, instead of handing a URL to ffmpeg:

1. THE PASSWORD STAYS OUT OF `ps`. A URL with the camera's password in it, given to a child process, is visible to every
   other process of the user for as long as that child lives. Here the password exists only in this process: it is used to
   answer the camera's Digest challenge, and the response hash (or, for a camera that only offers Basic, the Basic header)
   goes down the socket. The request line carries `rtsp://host:port/path` and nothing else.
2. THE NETWORK ACCESS IS THE HUB'S. On macOS, Local Network permission is granted per program, and a Homebrew binary
   that was never granted it gets "No route to host" to a LAN device. The hub already reaches the printers, so a socket
   opened here works wherever the printers do; a child process may not inherit that. The only child left (the decoder)
   reads bytes from a pipe and never touches the network.

TCP only (RTP interleaved on the RTSP connection): one socket, nothing to open in a firewall, no UDP ports that Local
Network permission might treat differently. Video only; audio is never set up.

AUTH, HONESTLY: a camera that offers only Basic gets the password base64-encoded (not hashed), and the hub sends it to
whatever answers at the configured address. If the camera's address were reassigned to another device on the LAN, that
device would be handed the credential. What limits it: the MAC rediscovery in `extra_cameras.py` moves to the camera's
real address when the configured one stops answering, and Digest is always preferred (`parse_challenge`), which sends a
hash and never the password. Use a camera account that is good for viewing only.

Errors are `RtspError` with a sentence written for a person. They never contain a request, a header, a URL with
credentials or the password; `unreachable` says whether the failure was at the network level (the camera may have moved).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import ssl
from typing import AsyncIterator
from urllib.parse import urlsplit

log = logging.getLogger("printerpilot.rtsp")

CONNECT_TIMEOUT_S = 5.0
REQUEST_TIMEOUT_S = 8.0
READ_TIMEOUT_S = 15.0           # no RTP for this long on a playing stream: it has stalled
KEEPALIVE_S = 25.0
MAX_BODY = 64 * 1024
START_CODE = b"\x00\x00\x00\x01"
MAX_FU_BYTES = 4 * 1024 * 1024  # one fragmented NAL (an IDR at this resolution is well under 1 MB) never needs more


class RtspError(Exception):
    """`reason` is a sentence for the customer. `unreachable` is True when the camera could not be reached at all."""

    def __init__(self, reason: str, fix: str = "", unreachable: bool = False) -> None:
        super().__init__(reason)
        self.reason, self.fix, self.unreachable = reason, fix, unreachable


# ------------------------------------------------------------------------------------------------ authentication
def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()       # noqa: S324 -- RTSP Digest is MD5 by definition (RFC 2617)


def parse_challenge(header_values: list[str]) -> dict[str, str] | None:
    """The best scheme the camera offered: Digest if any, else Basic. {"scheme": ..., params...} or None."""
    best: dict[str, str] | None = None
    for v in header_values:
        scheme = v.strip().split(None, 1)[0].lower() if v.strip() else ""
        if scheme == "digest":
            params = dict((k.lower(), a if a is not None else b) for k, a, b in
                          re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', v))
            params["scheme"] = "digest"
            return params
        if scheme == "basic" and best is None:
            best = {"scheme": "basic"}
    return best


class _Auth:
    """Builds the Authorization header for each request from a challenge. Holds the password only as long as the
    session lives, and never formats it into anything but the hash (Digest) or the Basic header."""

    def __init__(self, user: str, password: str, challenge: dict[str, str]) -> None:
        self._user, self._pw, self._ch = user, password, challenge
        self._nc = 0

    def header(self, method: str, uri: str) -> str:
        if self._ch["scheme"] == "basic":
            return "Basic " + base64.b64encode(f"{self._user}:{self._pw}".encode()).decode()
        ch = self._ch
        realm, nonce = ch.get("realm", ""), ch.get("nonce", "")
        ha1 = _md5(f"{self._user}:{realm}:{self._pw}")
        ha2 = _md5(f"{method}:{uri}")
        qops = [q.strip() for q in ch.get("qop", "").split(",") if q.strip()]
        parts = [f'username="{self._user}"', f'realm="{realm}"', f'nonce="{nonce}"', f'uri="{uri}"']
        if "auth" in qops:
            self._nc += 1
            nc, cnonce = f"{self._nc:08x}", os.urandom(8).hex()
            resp = _md5(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")
            parts += [f'response="{resp}"', "qop=auth", f"nc={nc}", f'cnonce="{cnonce}"']
        else:
            parts.append(f'response="{_md5(f"{ha1}:{nonce}:{ha2}")}"')
        if ch.get("opaque"):
            parts.append(f'opaque="{ch["opaque"]}"')
        return "Digest " + ", ".join(parts)


# ------------------------------------------------------------------------------------------------ SDP
def parse_sdp(sdp: str) -> dict:
    """The first video section: {"control", "payload", "sps_pps": [bytes...]}. Raises RtspError if there is no H.264."""
    video: dict | None = None
    for line in sdp.replace("\r", "").split("\n"):
        if line.startswith("m="):
            if video is not None:
                break                                  # only the first video section is read
            if line.startswith("m=video"):
                video = {"control": None, "payload": None, "h264": False, "sps_pps": []}
                parts = line.split()
                if len(parts) >= 4 and parts[3].isdigit():
                    video["payload"] = int(parts[3])
            continue
        if video is None:
            continue
        if line.startswith("a=control:"):
            video["control"] = line[len("a=control:"):].strip()
        elif line.startswith("a=rtpmap:") and "H264" in line.upper():
            video["h264"] = True
        elif line.startswith("a=fmtp:") and "sprop-parameter-sets=" in line:
            sets = line.split("sprop-parameter-sets=", 1)[1].split(";")[0].strip()
            for item in sets.split(","):
                try:
                    video["sps_pps"].append(base64.b64decode(item + "=" * (-len(item) % 4)))
                except ValueError:
                    pass
    if not video or not video["h264"]:
        raise RtspError("The camera is not sending H.264 video, which is all the hub can read.")
    return video


# ------------------------------------------------------------------------------------------------ RTP / H.264
class H264Depacketizer:
    """RFC 6184: single NAL units, STAP-A aggregates and FU-A fragments, out as Annex-B (start-code) NAL units."""

    def __init__(self) -> None:
        self._fu: bytearray | None = None
        self._warned_overflow = False

    def feed(self, rtp: bytes) -> list[bytes]:
        if len(rtp) < 13 or rtp[0] >> 6 != 2:
            return []
        cc = rtp[0] & 0x0F
        off = 12 + 4 * cc
        if rtp[0] & 0x10:                                       # header extension
            if len(rtp) < off + 4:
                return []
            off += 4 + 4 * int.from_bytes(rtp[off + 2:off + 4], "big")
        end = len(rtp)
        if rtp[0] & 0x20 and end > off:                         # padding
            end -= rtp[-1]
        pl = rtp[off:end]
        if not pl:
            return []
        t = pl[0] & 0x1F
        if 1 <= t <= 23:
            return [START_CODE + pl]
        if t == 24:                                             # STAP-A
            out, i = [], 1
            while i + 2 <= len(pl):
                n = int.from_bytes(pl[i:i + 2], "big")
                i += 2
                if n == 0 or i + n > len(pl):
                    break
                out.append(START_CODE + pl[i:i + n])
                i += n
            return out
        if t == 28 and len(pl) >= 2:                            # FU-A
            start, fin = bool(pl[1] & 0x80), bool(pl[1] & 0x40)
            if start:
                self._fu = bytearray(START_CODE + bytes([(pl[0] & 0xE0) | (pl[1] & 0x1F)]))
            if self._fu is None:
                return []
            self._fu += pl[2:]
            if len(self._fu) > MAX_FU_BYTES:             # a lost end-fragment must not grow this forever
                self._fu = None
                if not self._warned_overflow:
                    self._warned_overflow = True
                    log.warning("rtsp: a fragmented NAL passed %d bytes without ending; dropped (logged once)", MAX_FU_BYTES)
                return []
            if fin:
                nal, self._fu = bytes(self._fu), None
                return [nal]
        return []


# ------------------------------------------------------------------------------------------------ the session
class RtspSession:
    """One playing video stream. Use as an async context manager, then iterate `nal_units()`."""

    def __init__(self, host: str, port: int, path: str, user: str | None = None, password: str | None = None,
                 tls: bool = False, on_tls=None) -> None:
        self.host, self.port = host, port
        # `tls`: RTSP inside TLS ("rtsps"), which is how a Bambu X1 / H2 / H3C serves its LAN liveview on port 322. The
        # printer's certificate is its own, signed by Bambu, for a name that is not its LAN address, so it is not
        # verified against anyone. `on_tls(ssl_object)` is how the driver remembers it instead (printer_certs.py), as it
        # does for MQTT and FTPS to the same printer.
        self._tls, self._on_tls = tls, on_tls
        self._base = f"{'rtsps' if tls else 'rtsp'}://{host}:{port}{path}"
        self._user, self._pw = user, password
        self._auth: _Auth | None = None
        self._cseq = 0
        self._session: str | None = None
        self._r: asyncio.StreamReader | None = None
        self._w: asyncio.StreamWriter | None = None
        self._channel = 0
        self._early: list[bytes] = []          # RTP packets that arrived before the reply to PLAY

    async def __aenter__(self) -> "RtspSession":
        await self.open()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    # ---- plumbing
    async def _request(self, method: str, url: str, extra: dict[str, str] | None = None) -> tuple[int, dict[str, list[str]], bytes]:
        assert self._w is not None and self._r is not None
        self._cseq += 1
        lines = [f"{method} {url} RTSP/1.0", f"CSeq: {self._cseq}", "User-Agent: PrinterPilot"]
        if self._session:
            lines.append(f"Session: {self._session}")
        if self._auth is not None:
            lines.append(f"Authorization: {self._auth.header(method, url)}")
        for k, v in (extra or {}).items():
            lines.append(f"{k}: {v}")
        self._w.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        await self._w.drain()
        return await self._read_response()

    async def _read_response(self) -> tuple[int, dict[str, list[str]], bytes]:
        assert self._r is not None
        while True:
            # A camera may begin streaming BEFORE it answers PLAY (Reolink does: RTCP and video arrive first), so
            # interleaved `$` frames can come ahead of a reply. They are kept, not dropped.
            b = await asyncio.wait_for(self._r.readexactly(1), REQUEST_TIMEOUT_S)
            if b == b"$":
                hdr = await asyncio.wait_for(self._r.readexactly(3), REQUEST_TIMEOUT_S)
                data = await asyncio.wait_for(self._r.readexactly(int.from_bytes(hdr[1:3], "big")), REQUEST_TIMEOUT_S)
                if hdr[0] == self._channel and len(self._early) < 512:
                    self._early.append(data)
                continue
            line = b + await asyncio.wait_for(self._r.readline(), REQUEST_TIMEOUT_S)
            if line.startswith(b"RTSP/"):
                break
        try:
            status = int(line.split()[1])
        except (IndexError, ValueError):
            raise RtspError("The camera sent an answer the hub could not read.") from None
        headers: dict[str, list[str]] = {}
        while True:
            h = await asyncio.wait_for(self._r.readline(), REQUEST_TIMEOUT_S)
            if h in (b"\r\n", b"\n", b""):
                break
            k, _, v = h.decode("latin-1").partition(":")
            headers.setdefault(k.strip().lower(), []).append(v.strip())
        body = b""
        n = int((headers.get("content-length") or ["0"])[0] or 0)
        if 0 < n <= MAX_BODY:
            body = await asyncio.wait_for(self._r.readexactly(n), REQUEST_TIMEOUT_S)
        return status, headers, body

    async def _authed(self, method: str, url: str, extra: dict[str, str] | None = None):
        status, headers, body = await self._request(method, url, extra)
        if status == 401:
            if self._user is None or self._pw is None:
                raise RtspError("The camera wants a user name and password and none is set up.")
            if self._auth is not None:
                raise RtspError("The camera refused the user name or password.",
                                "Check the camera's password in the Keychain.")
            ch = parse_challenge(headers.get("www-authenticate", []))
            if ch is None:
                raise RtspError("The camera asked for a login the hub does not support.")
            self._auth = _Auth(self._user, self._pw, ch)
            status, headers, body = await self._request(method, url, extra)
            if status == 401:
                raise RtspError("The camera refused the user name or password.",
                                "Check the camera's password in the Keychain.")
        return status, headers, body

    # ---- lifecycle
    async def open(self) -> list[bytes]:
        """Connect, DESCRIBE, SETUP, PLAY. Returns the SPS/PPS the camera announced (Annex-B), possibly empty."""
        try:
            ctx = None
            if self._tls:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            self._r, self._w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port, ssl=ctx),
                                                      CONNECT_TIMEOUT_S)
            if ctx is not None and self._on_tls is not None:
                self._on_tls(self._w.get_extra_info("ssl_object"))       # before any password is sent
        except (OSError, asyncio.TimeoutError) as e:
            log.info("rtsp %s:%s did not answer (%s)", self.host, self.port, type(e).__name__)
            raise RtspError("The camera could not be reached.", "Check that it is switched on and on the network.",
                            unreachable=True) from None
        try:
            return await self._handshake()
        except RtspError:
            await self.close()
            raise
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError) as e:
            await self.close()
            log.info("rtsp %s:%s handshake failed (%s)", self.host, self.port, type(e).__name__)
            raise RtspError("The camera stopped answering while the hub was connecting.") from None

    async def _handshake(self) -> list[bytes]:
        st, _, _ = await self._request("OPTIONS", self._base)
        st, headers, body = await self._authed("DESCRIBE", self._base, {"Accept": "application/sdp"})
        if st == 404:
            raise RtspError("The camera has no video at that path.", "Check the camera's stream path.")
        if st != 200:
            raise RtspError(f"The camera would not describe its video (RTSP {st}).")
        video = parse_sdp(body.decode("utf-8", "replace"))
        base = (headers.get("content-base") or [self._base])[0]
        ctl = video["control"]
        if not ctl or ctl == "*":
            track = self._base
        elif ctl.lower().startswith("rtsp://"):
            track = ctl
        else:
            track = base.rstrip("/") + "/" + ctl.lstrip("/")
        # Never carry credentials in a URL, even if the camera announces one.
        sp = urlsplit(track)
        if sp.username or sp.password:
            track = f"rtsp://{sp.hostname}:{sp.port or self.port}{sp.path}" + (f"?{sp.query}" if sp.query else "")
        st, headers, _ = await self._authed("SETUP", track, {"Transport": "RTP/AVP/TCP;unicast;interleaved=0-1"})
        if st != 200:
            raise RtspError(f"The camera would not start its video (RTSP {st}).")
        sess = (headers.get("session") or [""])[0].split(";")[0].strip()
        self._session = sess or None
        m = re.search(r"interleaved=(\d+)", (headers.get("transport") or [""])[0])
        self._channel = int(m.group(1)) if m else 0
        st, _, _ = await self._authed("PLAY", self._base, {"Range": "npt=0.000-"})
        if st != 200:
            raise RtspError(f"The camera would not play its video (RTSP {st}).")
        return [START_CODE + b for b in video["sps_pps"] if b]

    async def close(self) -> None:
        w, self._w, self._r = self._w, None, None
        if w is None:
            return
        try:
            if self._session:
                self._cseq += 1
                lines = [f"TEARDOWN {self._base} RTSP/1.0", f"CSeq: {self._cseq}", f"Session: {self._session}"]
                if self._auth is not None:
                    lines.append(f"Authorization: {self._auth.header('TEARDOWN', self._base)}")
                w.write(("\r\n".join(lines) + "\r\n\r\n").encode())
                await asyncio.wait_for(w.drain(), 1.0)
        except Exception:                                       # noqa: BLE001 -- best effort; the socket closes anyway
            pass
        try:
            w.close()
            await asyncio.wait_for(w.wait_closed(), 1.0)
        except Exception:                                       # noqa: BLE001
            pass

    # ---- reading
    async def nal_units(self, announced: list[bytes] | None = None) -> AsyncIterator[bytes]:
        """Annex-B NAL units, SPS/PPS first when the camera announced them. Ends by raising RtspError (a stalled or
        dropped stream); the caller reconnects."""
        assert self._r is not None and self._w is not None
        for n in announced or []:
            yield n
        dep = H264Depacketizer()
        early, self._early = self._early, []
        for data in early:
            for nal in dep.feed(data):
                yield nal
        keepalive = asyncio.create_task(self._keepalive())
        try:
            while True:
                try:
                    b = await asyncio.wait_for(self._r.readexactly(1), READ_TIMEOUT_S)
                    if b == b"$":
                        hdr = await asyncio.wait_for(self._r.readexactly(3), READ_TIMEOUT_S)
                        ch, n = hdr[0], int.from_bytes(hdr[1:3], "big")
                        data = await asyncio.wait_for(self._r.readexactly(n), READ_TIMEOUT_S)
                        if ch == self._channel:
                            for nal in dep.feed(data):
                                yield nal
                    else:                                       # an RTSP reply to a keepalive: skip its header block
                        while True:
                            line = await asyncio.wait_for(self._r.readline(), READ_TIMEOUT_S)
                            if line in (b"\r\n", b"\n", b""):
                                break
                except asyncio.TimeoutError:
                    raise RtspError("The camera stopped sending pictures.") from None
                except (asyncio.IncompleteReadError, ConnectionError, OSError, ValueError):
                    raise RtspError("The camera dropped the connection.") from None
        finally:
            keepalive.cancel()

    async def _keepalive(self) -> None:
        try:
            while True:
                await asyncio.sleep(KEEPALIVE_S)
                w = self._w
                if w is None:
                    return
                self._cseq += 1
                lines = [f"OPTIONS {self._base} RTSP/1.0", f"CSeq: {self._cseq}"]
                if self._session:
                    lines.append(f"Session: {self._session}")
                if self._auth is not None:
                    lines.append(f"Authorization: {self._auth.header('OPTIONS', self._base)}")
                w.write(("\r\n".join(lines) + "\r\n\r\n").encode())
                await w.drain()
        except (asyncio.CancelledError, Exception):             # noqa: BLE001 -- the read loop reports a dead socket
            return
