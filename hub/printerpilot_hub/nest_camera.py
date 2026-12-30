"""Google Nest cameras as additional printer cameras (the two Nest cams over the Snapmaker U1 and the SV08 Max).

CONFIG, in the printer's entry in printers.json, inside `extra_cameras` (see extra_cameras.py):

    {"name": "Nest (top)", "kind": "nest", "device": "<the SDM device id>",
     "credential": {"keychain": {"service": "printer-credentials", "account": "NEST_CAMERA_TOKEN_B64"}}}

THE SECRET IS NEVER IN THE FILE. The Keychain item is base64 JSON with `refresh_token`, `client_id`, `client_secret` and
`project_id` (Google Device Access). It is read when a new access token is needed, parsed in memory, and never logged,
returned, written to disk or put in argv. The short-lived access token is cached in memory until a minute before it expires.

HOW A PICTURE ARRIVES. Nest cameras of this generation speak WebRTC only (no RTSP). This process is the WebRTC client
(`aiortc`, pure Python, BSD): it makes an offer (receive-only audio and video plus a data channel, which Google requires),
sends it with `sdm.devices.commands.CameraLiveStream.GenerateWebRtcStream`, applies the answer, decodes the video and hands
JPEGs to the same `/v1/cameras/{id}/live` and `/snapshot` routes every other camera uses.

ONE STREAM PER CAMERA, SHARED. However many phones and Macs look at once there is one Google stream. It is extended
(`ExtendWebRtcStream`) before Google's five-minute expiry while anyone is watching, and stopped (`StopWebRtcStream`) about a
minute after the last viewer leaves, so a camera nobody opens costs Google nothing.

GOOGLE RATE-LIMITS STREAM STARTS. A failed start is never retried in a loop: the next attempt waits (30 s, then doubling to
10 min; at least 5 min after Google says the quota is used up or the sign-in was refused) and every viewer in that window is
told, in words, what is wrong without Google being asked again.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import time
from typing import Any, AsyncIterator, Callable

import httpx

from .credentials import StoreUnavailable, default_store
from .drivers.base import DriverError, Unsupported

log = logging.getLogger("printerpilot.nest")

OAUTH_URL = "https://oauth2.googleapis.com/token"
SDM_BASE = "https://smartdevicemanagement.googleapis.com/v1"
HTTP_TIMEOUT_S = 20.0

FIRST_FRAME_S = 25.0            # offer sent to first picture, including Google's side
LIVE_FRAME_GAP_S = 0.33         # the live view is about three pictures a second
STALL_S = 15.0                  # no picture from a stream that said it was up: it is dead, not slow
EXTEND_BEFORE_EXPIRY_S = 60.0   # Google's stream lasts 5 minutes; extend with a minute to spare
IDLE_STOP_S = 60.0              # nobody watching for this long: tell Google to stop
BACKOFF_FIRST_S, BACKOFF_MAX_S = 30.0, 600.0
BACKOFF_HARD_MIN_S = 300.0      # quota used up, or sign-in refused: do not even ask again for five minutes
RESTART_MIN_GAP_S = 5.0         # a healthy stream that dropped may restart, but never faster than this
MAX_WIDTH = 1280                # pictures are scaled down to this (a phone does not need 1080p, and it is a third of the bytes)
JPEG_QUALITY = 78

DEVICE_RE = re.compile(r"^[A-Za-z0-9_\-]{8,200}$")
RECONNECT = ("Google needs you to reconnect the Nest cameras.",
             "On the Mac mini, sign in to Google Device Access again for the Nest cameras (the saved Nest sign-in was refused).")


class NestError(Exception):
    """A plain-words failure. `hard` = do not ask Google again for a while (see BACKOFF_HARD_MIN_S)."""

    def __init__(self, reason: str, fix: str = "", hard: bool = False) -> None:
        super().__init__(reason)
        self.reason, self.fix, self.hard = reason, fix, hard

    def as_driver_error(self) -> DriverError:
        return DriverError(self.reason, self.fix)


def normalise_device(device: str) -> str | None:
    """The bare device id from either the id or the full `enterprises/<project>/devices/<id>` name; None if it is neither."""
    d = device.strip().rsplit("/", 1)[-1] if isinstance(device, str) else ""
    return d if DEVICE_RE.match(d) else None


# ------------------------------------------------------------------------------------------------ Google's API
class SdmClient:
    """OAuth + the SDM `executeCommand` call. `transport` is injectable (tests use httpx.MockTransport); nothing else here
    reaches the network."""

    def __init__(self, read_secret: Callable[[], Any], *, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._read_secret = read_secret          # async () -> str | None   (the base64 JSON, straight from the Keychain)
        self._transport, self._clock = transport, clock
        self._token: str | None = None
        self._token_until = 0.0
        self._project = ""
        self._lock = asyncio.Lock()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, transport=self._transport)

    async def _refresh(self) -> str:
        try:
            raw = await self._read_secret()
        except StoreUnavailable:
            raise NestError("The hub could not read the Nest sign-in from the Keychain.",
                            "Unlock the Mac's login Keychain, or check the hub is running as you.") from None
        if not raw:
            raise NestError(*RECONNECT, hard=True)
        try:
            t = json.loads(base64.b64decode(raw))
            form = {"refresh_token": t["refresh_token"], "client_id": t["client_id"],
                    "client_secret": t["client_secret"], "grant_type": "refresh_token"}
            self._project = t["project_id"]
        except Exception:                                    # noqa: BLE001 -- never echo what was in the item
            raise NestError("The saved Nest sign-in in the Keychain is not in the form the hub expects.",
                            "Save the Nest sign-in again.", hard=True) from None
        try:
            async with self._client() as c:
                r = await c.post(OAUTH_URL, data=form)
        except httpx.HTTPError:
            raise NestError("The hub could not reach Google to sign in to the Nest cameras.",
                            "Check the Mac mini's internet connection.") from None
        finally:
            form = None
        if r.status_code in (400, 401):
            raise NestError(*RECONNECT, hard=True)            # invalid_grant: revoked, expired (a test-mode token lives 7 days) or changed
        if r.status_code == 429:
            raise NestError("Google is limiting sign-ins for the Nest cameras right now.", "It will try again in a few minutes.", hard=True)
        if r.status_code != 200:
            raise NestError("Google would not sign the hub in to the Nest cameras just now.", "It will try again shortly.")
        try:
            body = r.json()
            tok, ttl = body["access_token"], float(body.get("expires_in", 3600))
        except Exception:                                    # noqa: BLE001
            raise NestError("Google's sign-in answer for the Nest cameras was not understood.", "It will try again shortly.") from None
        self._token, self._token_until = tok, self._clock() + max(60.0, ttl - 60.0)
        return tok

    async def token(self) -> str:
        async with self._lock:
            if self._token and self._clock() < self._token_until:
                return self._token
            return await self._refresh()

    def forget_token(self) -> None:
        self._token = None

    async def command(self, device: str, command: str, params: dict[str, Any]) -> dict[str, Any]:
        """One `executeCommand`; returns `results`. One retry only, and only after a 401 (the cached token went stale early)."""
        for attempt in (0, 1):
            tok = await self.token()
            url = f"{SDM_BASE}/enterprises/{self._project}/devices/{device}:executeCommand"
            try:
                async with self._client() as c:
                    r = await c.post(url, json={"command": f"sdm.devices.commands.CameraLiveStream.{command}", "params": params},
                                     headers={"Authorization": f"Bearer {tok}"})
            except httpx.HTTPError:
                raise NestError("The hub could not reach Google to open the Nest camera.", "Check the Mac mini's internet connection.") from None
            if r.status_code == 401 and attempt == 0:
                self.forget_token()
                continue
            return self._results(r)
        raise NestError(*RECONNECT, hard=True)               # pragma: no cover -- the loop always returns or raises

    @staticmethod
    def _results(r: httpx.Response) -> dict[str, Any]:
        if r.status_code == 200:
            try:
                res = r.json().get("results")
            except Exception:                                # noqa: BLE001
                res = None
            return res if isinstance(res, dict) else {}
        try:
            err = r.json().get("error") or {}
        except Exception:                                    # noqa: BLE001
            err = {}
        status, msg = str(err.get("status", "")), str(err.get("message", "")).lower()
        if r.status_code in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            raise NestError(*RECONNECT, hard=True)
        if r.status_code == 429 or status == "RESOURCE_EXHAUSTED":
            raise NestError("Google's limit on Nest camera streams has been reached.",
                            "The camera will work again in a few minutes. The hub is not asking Google again until then.", hard=True)
        if r.status_code == 404 or status == "NOT_FOUND":
            raise NestError("Google cannot find this Nest camera on the connected account.",
                            "Check the camera is still shared with the Device Access project.", hard=True)
        if r.status_code == 400 and (status == "FAILED_PRECONDITION" or "offline" in msg or "unavailable" in msg):
            raise NestError("The Nest camera is offline.", "Check it has power and Wi-Fi.")
        raise NestError("Google would not open the Nest camera just now.", "It will try again shortly.")


def sanitise_answer(sdp: str) -> str:
    """Make Google's answer parseable by aiortc. Measured against real Nest cameras, Google's answer has:
    (1) candidate lines with an EMPTY foundation (`a=candidate: 1 udp ...`), which aiortc rejects outright: give them one;
    (2) TCP / SSL-TCP candidates, which aiortc cannot use (UDP only): dropped, the UDP ones remain;
    (3) payload types listed twice on the `m=` line (`99 100 99 100`): listed once.
    Nothing else is touched."""
    out: list[str] = []
    n = 0
    for line in sdp.replace("\r\n", "\n").split("\n"):
        if not line:
            continue
        if line.startswith("a=candidate:"):
            line_body = line[len("a=candidate:"):]
            parts = line_body.split()
            if line_body.startswith(" "):                    # empty foundation: the first token is the component
                n += 1
                parts = [str(n)] + parts
            if len(parts) < 3 or parts[2].lower() != "udp":
                continue
            line = "a=candidate:" + " ".join(parts)
        elif line.startswith("m="):
            f = line.split(" ")
            if len(f) > 4:
                seen: list[str] = []
                for pt in f[3:]:
                    if pt not in seen:
                        seen.append(pt)
                line = " ".join(f[:3] + seen)
        out.append(line)
    return "\r\n".join(out) + "\r\n"


# ------------------------------------------------------------------------------------------------ the WebRTC end
class AiortcPeer:
    """The real WebRTC client. Imported lazily: a hub without aiortc still starts, and says so in words when a Nest camera is opened."""

    def __init__(self, rotate: int = 0) -> None:
        self._rotate = rotate
        try:
            from aiortc import RTCPeerConnection
        except ImportError:
            raise NestError("This hub does not have its video library for Nest cameras installed.",
                            "Install aiortc in the hub's Python environment (pip install aiortc) and restart the hub.") from None
        self._pc = RTCPeerConnection()
        self._frame: Any = None
        self._seq = 0
        self._cond = asyncio.Condition()
        self.dead: str | None = None
        self._tasks: list[asyncio.Task] = []
        self.last_frame_at = 0.0

        @self._pc.on("connectionstatechange")
        async def _on_state() -> None:
            if self._pc.connectionState in ("failed", "closed"):
                await self._die("The Nest camera's video connection dropped.")

        @self._pc.on("track")
        def _on_track(track: Any) -> None:
            self._tasks.append(asyncio.create_task(self._read(track, track.kind == "video")))

    async def _die(self, why: str) -> None:
        if self.dead is None:
            self.dead = why
        async with self._cond:
            self._cond.notify_all()

    async def _read(self, track: Any, keep: bool) -> None:
        """Every received track MUST be read or aiortc queues its frames forever; audio is read and dropped."""
        while True:
            try:
                f = await track.recv()
            except asyncio.CancelledError:
                raise
            except Exception:                                # noqa: BLE001 -- MediaStreamError at the end of a track
                if keep:
                    await self._die("The Nest camera stopped sending video.")
                return
            if keep:
                self._frame, self._seq, self.last_frame_at = f, self._seq + 1, time.monotonic()
                async with self._cond:
                    self._cond.notify_all()

    async def create_offer(self) -> str:
        pc = self._pc
        pc.addTransceiver("audio", direction="recvonly")
        pc.addTransceiver("video", direction="recvonly")
        pc.createDataChannel("dataSendChannel")              # Google refuses an offer without one
        await pc.setLocalDescription(await pc.createOffer())  # aiortc gathers every candidate before this returns
        return pc.localDescription.sdp

    async def accept_answer(self, sdp: str) -> None:
        from aiortc import RTCSessionDescription
        await self._pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="answer"))

    @property
    def seq(self) -> int:
        return self._seq

    async def next_jpeg(self, after: int, timeout: float) -> tuple[int, bytes]:
        """The newest picture whose number is above `after`, as a JPEG. Raises NestError if the stream died or stalled."""
        end = time.monotonic() + timeout
        async with self._cond:
            while self._seq <= after:
                if self.dead:
                    raise NestError(self.dead, "It will reconnect when the camera is opened again.")
                left = end - time.monotonic()
                if left <= 0:
                    raise NestError("The Nest camera did not send a picture in time.", "Check it has power and Wi-Fi.")
                try:
                    await asyncio.wait_for(self._cond.wait(), left)
                except asyncio.TimeoutError:
                    pass
            frame, seq = self._frame, self._seq
        return seq, await asyncio.to_thread(self._encode, frame, self._rotate)

    @staticmethod
    def _encode(frame: Any, rotate: int = 0) -> bytes:
        img = frame.to_image()
        if rotate:                                           # a camera mounted on its side: turn it upright (clockwise degrees)
            img = img.rotate(-rotate, expand=True)
        if img.width > MAX_WIDTH:
            img = img.resize((MAX_WIDTH, round(img.height * MAX_WIDTH / img.width)))
        out = io.BytesIO()
        img.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY)
        return out.getvalue()

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        try:
            await asyncio.wait_for(self._pc.close(), 5)
        except Exception:                                    # noqa: BLE001 -- closing must never raise into the caller
            pass
        self.dead = self.dead or "closed"


# ------------------------------------------------------------------------------------------------ one shared stream
class _Live:
    """One running Google stream: the peer, its media session id and the tasks that keep it alive."""

    def __init__(self, peer: Any, media_session: str, expires_at: float) -> None:
        self.peer, self.media_session, self.expires_at = peer, media_session, expires_at
        self.keeper: asyncio.Task | None = None


def _parse_expiry(results: dict[str, Any], now: float) -> float:
    """Seconds-on-our-clock when Google says the stream ends. Google sends an RFC3339 `expiresAt`; if it is missing or odd,
    assume the documented five minutes, because extending too early is harmless and too late loses the picture."""
    from datetime import datetime, timezone
    try:
        s = str(results["expiresAt"]).replace("Z", "+00:00")
        left = (datetime.fromisoformat(s) - datetime.now(timezone.utc)).total_seconds()
        if 0 < left < 3600:
            return now + left
    except Exception:                                        # noqa: BLE001
        pass
    return now + 300.0


class NestStreamer:
    """Everything about ONE camera's stream: start, share, extend, stop, back off. The camera class below is a thin shell."""

    def __init__(self, name: str, device: str, sdm: SdmClient, *, peer_factory: Callable[[], Any] = AiortcPeer,
                 clock: Callable[[], float] = time.monotonic, idle_stop_s: float = IDLE_STOP_S,
                 extend_before_s: float = EXTEND_BEFORE_EXPIRY_S, tick_s: float = 1.0) -> None:
        self.name, self.device, self.sdm = name, device, sdm
        self._peer_factory, self._clock = peer_factory, clock
        self._idle_stop_s, self._extend_before_s, self._tick_s = idle_stop_s, extend_before_s, tick_s
        self._live: _Live | None = None
        self._viewers = 0
        self._start_lock = asyncio.Lock()
        self._blocked_until = 0.0
        self._last_start = -1e9
        self._fails = 0
        self._last_error: NestError | None = None
        self._idle_since: float | None = None
        self.starts = 0                                       # Google stream starts so far (tests and the logs read it)

    # ---- viewers
    @property
    def viewers(self) -> int:
        return self._viewers

    async def acquire(self) -> _Live:
        """Count a viewer and return the running stream, starting one only if none is up. Raises DriverError in words."""
        self._viewers += 1
        self._idle_since = None
        try:
            return await self._ensure()
        except BaseException:
            self.release()
            raise

    def release(self) -> None:
        self._viewers = max(0, self._viewers - 1)
        if self._viewers == 0:
            self._idle_since = self._clock()

    async def _ensure(self) -> _Live:
        async with self._start_lock:
            live = self._live
            if live is not None and live.peer.dead is None:
                return live
            if live is not None:                              # it died under us: say goodbye to Google properly, then restart
                await self._teardown(live, stop=True)
            now = self._clock()
            if now < self._blocked_until and self._last_error is not None:
                raise self._explain(self._last_error, self._blocked_until - now)
            if now - self._last_start < RESTART_MIN_GAP_S:
                raise DriverError("The Nest camera stream is restarting.", "Try again in a few seconds.")
            self._last_start = now
            try:
                self._live = await self._start()
            except NestError as e:
                wait = self._back_off(e)
                log.warning("nest %s: could not start a stream (%s); next attempt in %.0f s", self.name, e.reason, wait)
                raise self._explain(e, wait) from None
            self._fails, self._last_error, self._blocked_until = 0, None, 0.0
            return self._live

    def _back_off(self, e: NestError) -> float:
        """Count a failure and block new Google calls for a while (doubling, 30 s to 10 min; 5 min at least if `hard`)."""
        self._fails += 1
        wait = min(BACKOFF_MAX_S, BACKOFF_FIRST_S * 2 ** (self._fails - 1))
        if e.hard:
            wait = max(wait, BACKOFF_HARD_MIN_S)
        self._blocked_until, self._last_error = self._clock() + wait, e
        return wait

    @staticmethod
    def _explain(e: NestError, wait: float) -> DriverError:
        mins = max(1, round(wait / 60)) if wait >= 60 else 0
        when = f"about {mins} minute{'s' if mins != 1 else ''}" if mins else f"{max(1, round(wait))} seconds"
        fix = (e.fix + " " if e.fix else "") + f"The hub will not ask Google again for {when}."
        return DriverError(e.reason, fix.strip())

    async def _start(self) -> _Live:
        peer = self._peer_factory()
        media_session = ""
        try:
            offer = await peer.create_offer()
            res = await self.sdm.command(self.device, "GenerateWebRtcStream", {"offerSdp": offer})
            ms = res.get("mediaSessionId")
            media_session = ms if isinstance(ms, str) else ""
            self.starts += 1
            answer = res.get("answerSdp")
            if not isinstance(answer, str) or not answer:
                raise NestError("Google did not give the Nest camera's video answer.", "It will try again shortly.")
            await peer.accept_answer(sanitise_answer(answer))
            live = _Live(peer, media_session, _parse_expiry(res, self._clock()))
            await peer.next_jpeg(0, FIRST_FRAME_S)            # the first real picture, or a plain failure
            live.keeper = asyncio.create_task(self._keep(live), name=f"nest-keep-{self.name}")
            return live
        except (NestError, asyncio.CancelledError):
            await self._close_peer(peer)
            await self._stop_google(media_session)            # Google was told to start one: tell it we are not using it
            raise
        except Exception as e:                                # noqa: BLE001 -- aiortc's own errors carry SDP (ICE credentials) in their text
            log.warning("nest %s: unexpected %s while starting the stream", self.name, type(e).__name__)   # the type only, never the message
            await self._close_peer(peer)
            await self._stop_google(media_session)
            raise NestError("The Nest camera's video connection could not be set up.", "It will try again shortly.") from None

    # ---- keeping it alive
    async def _keep(self, live: _Live) -> None:
        """Every tick: leave if the stream died; stop if nobody has watched for IDLE_STOP_S; extend before Google's expiry."""
        try:
            while live.peer.dead is None:
                await asyncio.sleep(self._tick_s)
                now = self._clock()
                if self._viewers == 0 and self._idle_since is not None and now - self._idle_since >= self._idle_stop_s:
                    return
                if now >= live.expires_at - self._extend_before_s:
                    try:
                        res = await self.sdm.command(self.device, "ExtendWebRtcStream", {"mediaSessionId": live.media_session})
                    except NestError as e:
                        log.warning("nest %s: could not extend the stream (%s)", self.name, e.reason)
                        self._back_off(e)
                        return                                # torn down below; the next viewer starts a fresh one (with back-off)
                    if isinstance(res.get("mediaSessionId"), str) and res["mediaSessionId"]:
                        live.media_session = res["mediaSessionId"]
                    live.expires_at = _parse_expiry(res, self._clock())
        except asyncio.CancelledError:
            raise
        finally:
            if self._live is live:
                await self._teardown(live, stop=True, keeper=False)

    async def _teardown(self, live: _Live, *, stop: bool, keeper: bool = True) -> None:
        if self._live is live:
            self._live = None
        if keeper and live.keeper is not None and live.keeper is not asyncio.current_task():
            live.keeper.cancel()
        await self._close_peer(live.peer)
        if stop:
            await self._stop_google(live.media_session)

    async def _stop_google(self, media_session: str) -> None:
        if not media_session:
            return
        try:
            await self.sdm.command(self.device, "StopWebRtcStream", {"mediaSessionId": media_session})
        except NestError as e:                                # Google also ends it itself at expiry; this is only good manners
            log.info("nest %s: stop was not accepted (%s)", self.name, e.reason)

    @staticmethod
    async def _close_peer(peer: Any) -> None:
        try:
            await peer.close()
        except Exception:                                     # noqa: BLE001
            pass

    async def shutdown(self) -> None:
        live = self._live
        if live is not None:
            await self._teardown(live, stop=True)


# ------------------------------------------------------------------------------------------------ the camera
class NestCamera:
    """Looks like the part of a Driver that `CameraHub` and the camera routes use, like `ExtraCamera`."""

    persistent_camera = False                                 # never held open by the recorder: extras are not recorded
    kind = "nest"

    def __init__(self, printer_id: str, cfg: Any, *, secret_store: Callable[[str], Any] = default_store,
                 sdm: SdmClient | None = None, peer_factory: Callable[[], Any] | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, **timing: Any) -> None:
        from .models import slugify
        self.printer_id, self.cfg = printer_id, cfg
        self.id = f"{printer_id}-xcam-{slugify(cfg.name)}"
        self.identity = {"id": printer_id, "camera": cfg.name}
        self.host = ""
        self.last_problem: str | None = None

        async def read_secret() -> str | None:
            store = secret_store(cfg.keychain_service)
            getter = getattr(store, "get_secret_strict", None)
            if getter is None:
                raise StoreUnavailable("this kind of secret store cannot hold the Nest sign-in")
            return await asyncio.to_thread(getter, cfg.keychain_account)

        self.sdm = sdm or SdmClient(read_secret, transport=transport)
        self.streamer = NestStreamer(cfg.name, cfg.device, self.sdm,
                                     peer_factory=peer_factory or (lambda: AiortcPeer(rotate=cfg.rotate)), **timing)

    def entry(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.cfg.name, "live_url": f"/v1/cameras/{self.id}/live",
                "snapshot_url": f"/v1/cameras/{self.id}/snapshot", "extra": True, "kind": "nest",
                "note": "Starts in a few seconds. Looking at it uses Google's stream, so it stops a minute after you leave."}

    def cameras(self) -> list[dict[str, Any]]:
        return [self.entry()]

    def camera_recovery(self, camera_id: str) -> dict[str, Any] | None:
        return None

    async def _viewer(self) -> _Live:
        try:
            return await self.streamer.acquire()
        except DriverError as e:
            self.last_problem = e.reason
            raise

    async def camera_stream(self, camera_id: str) -> AsyncIterator[bytes]:
        if camera_id != self.id:
            raise Unsupported("no such camera")
        live = await self._viewer()
        try:
            last = 0
            while True:
                try:
                    last, jpeg = await live.peer.next_jpeg(last, STALL_S)
                except NestError as e:
                    self.last_problem = e.reason
                    raise e.as_driver_error() from None
                self.last_problem = None
                yield jpeg
                await asyncio.sleep(LIVE_FRAME_GAP_S)
        finally:
            self.streamer.release()

    async def camera_snapshot(self, camera_id: str) -> bytes:
        if camera_id != self.id:
            raise Unsupported("no such camera")
        live = await self._viewer()
        try:
            _, jpeg = await live.peer.next_jpeg(live.peer.seq - 1, FIRST_FRAME_S)
            self.last_problem = None
            return jpeg
        except NestError as e:
            self.last_problem = e.reason
            raise e.as_driver_error() from None
        finally:
            self.streamer.release()

    async def close(self) -> None:
        await self.streamer.shutdown()
