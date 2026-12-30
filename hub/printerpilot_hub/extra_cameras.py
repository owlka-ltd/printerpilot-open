"""Additional cameras on a printer (a second camera on the SV08 Max), read over RTSP.

CONFIG, in the printer's entry in printers.json (next to `options`):

    "extra_cameras": [
      {"name": "Front", "kind": "rtsp", "host": "192.168.50.22", "mac": "02:00:5e:10:00:01", "port": 554,
       "path": "/h264Preview_01_sub", "user": "admin",
       "credential": {"keychain": {"service": "printer-credentials", "account": "side-camera-password"}}}
    ]

THE PASSWORD IS NEVER IN THE FILE. `credential` is a reference to a Keychain item and nothing else; any field that looks
like a password, a URL (which can carry one) or a token is refused in words. The secret is read from the Keychain each
time a connection is opened, held in memory for that connection, and never logged, returned, or put in argv.

HOW A FRAME ARRIVES. `rtsp.RtspSession` (in this process, so with the hub's own network permission) pulls H.264 off the
camera; the bytes go to a decoder that turns them into JPEGs. The decoder is the only child process and it reads a pipe:
no URL, no password and no network. Today the decoder is ffmpeg when the Mac has it; see `FfmpegDecoder`.

THE CAMERA MOVES. If the configured address does not answer (or answers as something else) and a MAC is configured, the
Mac's ARP table is read (read-only, `arp -an`) for that MAC and the new address is used and logged.

Cameras are served by the SAME routes as a printer's own camera (`/v1/cameras/{id}/live` and `/snapshot`); they are listed
in the printer's `cameras` with `"extra": true`. They are never the row's picture and the recorder never records them.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable

from . import hostos
from .credentials import StoreUnavailable, default_store
from .drivers.base import DriverError, Unsupported, iter_mjpeg
from .models import slugify
from .rtsp import RtspError, RtspSession

log = logging.getLogger("printerpilot.extra_camera")

MAX_PER_PRINTER = 8
HOST_RE = re.compile(r"^[A-Za-z0-9._-]{1,253}$|^\[[0-9A-Fa-f:]+\]$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{1,2})([:-])(?:[0-9A-Fa-f]{1,2}\2){4}[0-9A-Fa-f]{1,2}$")
ALLOWED_KEYS = {"name", "kind", "host", "mac", "port", "path", "user", "credential", "device", "rotate"}
NEST_KEYS = {"name", "kind", "device", "credential", "rotate"}
#: Field names that mean "a secret written into the file". Refused by NAME, whatever the value is.
SECRETY_KEYS = {"password", "passwd", "pass", "pwd", "secret", "token", "key", "apikey", "api_key", "url", "rtsp_url",
                "uri", "stream_url", "credentials", "auth"}
FIRST_FRAME_S = 15.0
SNAPSHOT_FPS_GAP_S = 0.33          # the live view is about three pictures a second
SWEEP_EVERY_S = 60.0
DECODER_STALL_S = 30.0             # no picture from the decoder for this long: it is stuck, not slow


class ExtraCameraConfigError(ValueError):
    """The camera config is refused. `reason` is a sentence for the customer and never contains a value from the file."""

    def __init__(self, reason: str, fix: str = "") -> None:
        super().__init__(reason)
        self.reason, self.fix = reason, fix


@dataclass(frozen=True)
class CameraConfig:
    name: str
    kind: str
    host: str
    mac: str | None
    port: int
    path: str
    user: str | None
    keychain_service: str | None
    keychain_account: str | None
    device: str | None = None          # kind "nest" only: the Google Device Access device id
    rotate: int = 0                    # kind "nest" only: degrees clockwise to turn the picture (0, 90, 180, 270)


def normalise_mac(mac: str) -> str:
    """Lower-case, every octet two digits: macOS prints `0:1a:...` where the camera's label says `00:1a:...`."""
    return ":".join(f"{int(o, 16):02x}" for o in re.split(r"[:-]", mac.strip()))


def parse_extra_cameras(raw: Any) -> list[CameraConfig]:
    """Strict. Raises `ExtraCameraConfigError` (plain words) for anything wrong; returns [] for no cameras."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ExtraCameraConfigError("extra_cameras must be a list of cameras.", "Check the printer's config file.")
    if len(raw) > MAX_PER_PRINTER:
        raise ExtraCameraConfigError(f"A printer can have at most {MAX_PER_PRINTER} extra cameras.")
    out: list[CameraConfig] = []
    seen: set[str] = set()
    for i, c in enumerate(raw, 1):
        label = f"Extra camera {i}"
        if not isinstance(c, dict):
            raise ExtraCameraConfigError(f"{label} is not a set of settings.")
        nm = c.get("name")
        if isinstance(nm, str) and nm.strip():
            label = f"Extra camera '{nm.strip()[:40]}'"
        bad = sorted(k for k in c if isinstance(k, str) and k.lower() in SECRETY_KEYS)
        if bad:
            raise ExtraCameraConfigError(
                f"{label} has a password, address or key written into the config file (field: {', '.join(bad)}). "
                "The hub does not accept secrets there.",
                "Remove it and use a Keychain reference: \"credential\": {\"keychain\": {\"service\": ..., \"account\": ...}}.")
        unknown = sorted(str(k) for k in c if k not in ALLOWED_KEYS)
        if unknown:
            raise ExtraCameraConfigError(f"{label} has settings the hub does not know ({', '.join(unknown)[:80]}).",
                                         "Remove them. Only name, kind, host, mac, port, path, user and credential are read.")
        if not isinstance(nm, str) or not nm.strip() or len(nm.strip()) > 40:
            raise ExtraCameraConfigError(f"{label} needs a name of 1 to 40 characters.")
        name = nm.strip()
        slug = slugify(name)
        if slug in seen:
            raise ExtraCameraConfigError(f"Two extra cameras are both called '{name}'.", "Give each its own name.")
        seen.add(slug)
        if c.get("kind") == "nest":
            out.append(_parse_nest(c, label, name))
            continue
        if c.get("kind") != "rtsp":
            raise ExtraCameraConfigError(f"{label} must have kind \"rtsp\" or \"nest\". Those are the only kinds the hub reads.")
        if "device" in c or "rotate" in c:
            raise ExtraCameraConfigError(f"{label} has a \"device\" or \"rotate\" setting, which only a \"nest\" camera uses.")
        host = c.get("host")
        if not isinstance(host, str) or not HOST_RE.match(host.strip()):
            raise ExtraCameraConfigError(f"{label} needs a host: the camera's IP address or name, with no path or login.")
        mac = c.get("mac")
        if mac is not None and (not isinstance(mac, str) or not MAC_RE.match(mac.strip())):
            raise ExtraCameraConfigError(f"{label} has a MAC address that does not look right.",
                                         "It should look like 02:00:5e:10:00:01.")
        port = c.get("port", 554)
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ExtraCameraConfigError(f"{label} needs a port from 1 to 65535.")
        path = c.get("path")
        if (not isinstance(path, str) or not path.startswith("/") or len(path) > 200 or "@" in path
                or "://" in path or re.search(r"[\s\x00-\x1f]", path)):
            raise ExtraCameraConfigError(f"{label} needs a stream path that starts with / and has no login in it.",
                                         "For a Reolink camera it is /h264Preview_01_sub.")
        user = c.get("user")
        if user is not None and (not isinstance(user, str) or not user or len(user) > 64
                                 or re.search(r"[\s:@\"\x00-\x1f]", user)):
            raise ExtraCameraConfigError(f"{label} has a user name that does not look right.")
        cred = c.get("credential")
        svc = acct = None
        if cred is not None:
            ok = (isinstance(cred, dict) and set(cred) == {"keychain"} and isinstance(cred["keychain"], dict)
                  and set(cred["keychain"]) == {"service", "account"}
                  and all(isinstance(cred["keychain"][k], str) and cred["keychain"][k].strip()
                          and len(cred["keychain"][k]) <= 128 and not re.search(r"[\x00-\x1f]", cred["keychain"][k])
                          for k in ("service", "account")))
            if not ok:
                raise ExtraCameraConfigError(
                    f"{label} has a credential that is not a Keychain reference. A password must never be written here.",
                    "Use {\"keychain\": {\"service\": ..., \"account\": ...}}.")
            svc, acct = cred["keychain"]["service"].strip(), cred["keychain"]["account"].strip()
        if (user is None) != (cred is None):
            raise ExtraCameraConfigError(f"{label} needs both a user and a Keychain credential, or neither.")
        out.append(CameraConfig(name, "rtsp", host.strip(), normalise_mac(mac) if mac else None, port, path, user, svc, acct))
    return out


def _parse_nest(c: dict, label: str, name: str) -> CameraConfig:
    """A Google Nest camera (nest_camera.py): a device id and a Keychain reference to the Device Access sign-in, nothing else."""
    from .nest_camera import normalise_device
    extra = sorted(str(k) for k in c if k not in NEST_KEYS)
    if extra:
        raise ExtraCameraConfigError(f"{label} is a Nest camera and has settings that do not apply to it ({', '.join(extra)[:80]}).",
                                     "Only name, kind, device, credential and rotate are read for a Nest camera.")
    dev = normalise_device(c.get("device"))                  # type: ignore[arg-type]
    if dev is None:
        raise ExtraCameraConfigError(f"{label} needs a \"device\": the Nest camera's Device Access id.",
                                     "List the cameras with Google Device Access and copy the long id after /devices/.")
    rot = c.get("rotate", 0)
    if isinstance(rot, bool) or rot not in (0, 90, 180, 270):
        raise ExtraCameraConfigError(f"{label} has a rotate setting that is not 0, 90, 180 or 270.")
    cred = c.get("credential")
    ok = (isinstance(cred, dict) and set(cred) == {"keychain"} and isinstance(cred["keychain"], dict)
          and set(cred["keychain"]) == {"service", "account"}
          and all(isinstance(cred["keychain"][k], str) and cred["keychain"][k].strip()
                  and len(cred["keychain"][k]) <= 128 and not re.search(r"[\x00-\x1f]", cred["keychain"][k])
                  for k in ("service", "account")))
    if not ok:
        raise ExtraCameraConfigError(
            f"{label} needs a Keychain reference for its Google sign-in. A token must never be written in the file.",
            "Use {\"keychain\": {\"service\": ..., \"account\": ...}}.")
    return CameraConfig(name, "nest", "", None, 0, "", None, cred["keychain"]["service"].strip(),
                        cred["keychain"]["account"].strip(), dev, rot)


def make_extra_camera(printer_id: str, cfg: CameraConfig, **kwargs: Any) -> Any:
    """The camera object for a parsed config. `kwargs` are the test seams; each kind takes the ones that mean something to it."""
    if cfg.kind == "nest":
        from .nest_camera import NestCamera
        return NestCamera(printer_id, cfg, **{k: v for k, v in kwargs.items() if k in NEST_SEAMS})
    return ExtraCamera(printer_id, cfg, **{k: v for k, v in kwargs.items() if k not in NEST_ONLY_SEAMS})


NEST_SEAMS = {"secret_store", "sdm", "peer_factory", "transport", "idle_stop_s", "extend_before_s", "tick_s"}
NEST_ONLY_SEAMS = NEST_SEAMS - {"secret_store"}


# ------------------------------------------------------------------------------------------------ the decoder
FFMPEG_CANDIDATES = ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg")


def find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg") or next((p for p in FFMPEG_CANDIDATES if os.path.exists(p)), None)


class FfmpegDecoder:
    """H.264 on stdin, JPEGs on stdout. The argv is fixed and carries no URL, no credential and no address: ffmpeg is
    never told where the camera is. `spawn` is injectable so a test can look at the exact argv."""

    def __init__(self, spawn: Callable[..., Any] | None = None, binary: Callable[[], str | None] = find_ffmpeg) -> None:
        self._spawn = spawn or hostos.spawn
        self._binary = binary

    def argv(self, binary: str) -> list[str]:
        return [binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-probesize", "32768", "-analyzeduration", "0",
                "-fflags", "nobuffer+discardcorrupt", "-f", "h264", "-i", "pipe:0", "-an", "-q:v", "5",
                "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]

    async def decode(self, nals: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        binary = self._binary()
        if not binary:
            raise Unsupported("no video decoder",
                              "This Mac has no video decoder installed for this camera. Install ffmpeg (brew install ffmpeg).")
        import subprocess
        proc = await self._spawn(*self.argv(binary), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, background=True)
        failure: list[BaseException] = []

        async def feed() -> None:
            try:
                async for n in nals:
                    proc.stdin.write(n)
                    await asyncio.wait_for(proc.stdin.drain(), DECODER_STALL_S)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except asyncio.CancelledError:
                raise
            except BaseException as e:                       # noqa: BLE001 -- handed to the reader below
                failure.append(e)
            finally:
                aclose = getattr(nals, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except BaseException:                    # noqa: BLE001 -- closing the camera side must not mask the cause
                        pass
                try:
                    proc.stdin.close()
                except Exception:                            # noqa: BLE001
                    pass

        async def chunks() -> AsyncIterator[bytes]:
            while True:
                try:
                    b = await asyncio.wait_for(proc.stdout.read(65536), DECODER_STALL_S)
                except asyncio.TimeoutError:
                    raise DriverError("The video decoder stopped producing pictures.",
                                      "The hub will try again when the camera is opened next.") from None
                if not b:
                    return
                yield b

        feeder = asyncio.create_task(feed())
        try:
            async for jpeg in iter_mjpeg(chunks()):
                yield jpeg
            if failure:
                raise failure[0]
            raise DriverError("camera stream ended", "The camera stopped sending pictures.")
        finally:
            feeder.cancel()
            try:
                hostos.kill_child(proc)
            except Exception:                                # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except Exception:                                # noqa: BLE001
                pass


# ------------------------------------------------------------------------------------------------ ARP
def parse_arp(text: str, mac: str) -> str | None:
    """The IPv4 address `arp -an` lists for this MAC, or None. `? (192.168.50.22) at 02:00:5e:10:00:01 on en0 ...`"""
    want = normalise_mac(mac)
    for line in text.splitlines():
        m = re.search(r"\((\d+\.\d+\.\d+\.\d+)\) at ([0-9a-fA-F:]+) ", line + " ")
        if not m:
            continue
        try:
            if normalise_mac(m.group(2)) == want:
                return m.group(1)
        except ValueError:
            continue
    return None


def read_arp_table() -> str:
    """Read-only. Blocking: callers run it in a thread."""
    try:
        r = hostos.run(["arp", "-an"], capture_output=True, text=True, timeout=5)
    except (OSError, Exception):                             # noqa: BLE001 -- a missing `arp` is just "cannot rediscover"
        return ""
    return r.stdout if r.returncode == 0 else ""


async def warm_arp(near_host: str) -> None:
    """Make the Mac ask the whole /24 who is there, so the ARP table has the camera's NEW address in it. One short TCP
    attempt per address; ARP is resolved before the attempt even leaves, whether or not anything listens."""
    parts = near_host.split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return
    prefix = ".".join(parts[:3])

    async def poke(i: int) -> None:
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(f"{prefix}.{i}", 554), 1.0)
            w.close()
        except Exception:                                    # noqa: BLE001
            pass

    await asyncio.gather(*(poke(i) for i in range(1, 255)))


# ------------------------------------------------------------------------------------------------ the camera
class ExtraCamera:
    """Looks like the part of a Driver that `CameraHub` and the camera routes use, for one extra camera."""

    persistent_camera = False                                 # never held open by the recorder: it does not record extras

    def __init__(self, printer_id: str, cfg: CameraConfig, *, secret_store: Callable[[str], Any] = default_store,
                 decoder: Any = None, connect: Callable[..., Any] = RtspSession,
                 arp_table: Callable[[], str] = read_arp_table, warm: Callable[[str], Any] = warm_arp) -> None:
        self.printer_id, self.cfg = printer_id, cfg
        self.id = f"{printer_id}-xcam-{slugify(cfg.name)}"
        self.identity = {"id": printer_id, "camera": cfg.name}
        self.host = cfg.host
        self._secret_store, self._decoder = secret_store, decoder or FfmpegDecoder()
        self._connect, self._arp, self._warm = connect, arp_table, warm
        self._last_sweep = 0.0
        self.last_problem: str | None = None

    def entry(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.cfg.name, "live_url": f"/v1/cameras/{self.id}/live",
                "snapshot_url": f"/v1/cameras/{self.id}/snapshot", "extra": True, "kind": "rtsp"}

    def cameras(self) -> list[dict[str, Any]]:
        return [self.entry()]

    def camera_recovery(self, camera_id: str) -> dict[str, Any] | None:
        return None

    # ---- the password
    async def _password(self) -> str | None:
        cfg = self.cfg
        if cfg.keychain_account is None:
            return None
        try:
            store = self._secret_store(cfg.keychain_service)
            getter = getattr(store, "get_secret_strict", None)
            if getter is None:
                raise StoreUnavailable("this kind of secret store cannot hold a camera password")
            secret = await asyncio.to_thread(getter, cfg.keychain_account)
        except StoreUnavailable as e:
            log.warning("camera %s: the Keychain could not be read (%s)", self.id, e)
            raise DriverError("The hub could not read this camera's password from the Keychain.",
                              "Unlock the Mac's login Keychain, or check the hub is running as you.") from None
        if not secret:
            raise DriverError("The Keychain has no password saved for this camera.",
                              "Save the camera's password in the Keychain and try again.")
        return secret

    # ---- finding it
    async def _lookup_mac(self) -> str | None:
        if not self.cfg.mac:
            return None
        ip = parse_arp(await asyncio.to_thread(self._arp), self.cfg.mac)
        if ip is None and time.monotonic() - self._last_sweep > SWEEP_EVERY_S:
            self._last_sweep = time.monotonic()
            await self._warm(self.host)
            ip = parse_arp(await asyncio.to_thread(self._arp), self.cfg.mac)
        return ip

    async def _open(self, password: str | None):
        """A playing RTSP session, trying the last known address first and the MAC's current address if that fails."""
        cfg = self.cfg
        tried: set[str] = set()
        last: RtspError | None = None
        for attempt in range(2):
            if attempt == 0:
                host = self.host
            else:
                host = await self._lookup_mac()
                if host is None or host in tried:
                    break
                log.info("camera %s: %s did not work; its MAC is now at %s", self.id, self.host, host)
            tried.add(host)
            sess = self._connect(host, cfg.port, cfg.path, cfg.user, password)
            try:
                announced = await sess.open()
            except RtspError as e:
                last = e
                if not cfg.mac:
                    break
                continue
            if host != self.host:
                log.info("camera %s moved from %s to %s (found by its MAC)", self.id, self.host, host)
                self.host = host
            return sess, announced
        assert last is not None
        raise DriverError(last.reason, last.fix or "Check the camera is on and reachable.")

    # ---- frames
    async def camera_stream(self, camera_id: str) -> AsyncIterator[bytes]:
        if camera_id != self.id:
            raise Unsupported("no such camera")
        password = await self._password()
        try:
            sess, announced = await self._open(password)
        finally:
            password = None
        async def nals() -> AsyncIterator[bytes]:
            try:
                async for n in sess.nal_units(announced):
                    yield n
            except RtspError as e:
                raise DriverError(e.reason, e.fix or "The camera stopped sending pictures.") from None
            finally:
                await sess.close()
        last = 0.0
        gen = self._decoder.decode(nals())
        try:
            async for jpeg in gen:
                now = time.monotonic()
                if now - last >= SNAPSHOT_FPS_GAP_S:
                    last = now
                    self.last_problem = None
                    yield jpeg
        except DriverError as e:
            self.last_problem = e.reason
            raise
        finally:
            await gen.aclose()

    async def camera_snapshot(self, camera_id: str) -> bytes:
        gen = self.camera_stream(camera_id)
        try:
            return await asyncio.wait_for(gen.__anext__(), FIRST_FRAME_S)
        except asyncio.TimeoutError:
            raise DriverError("The camera did not send a picture in time.",
                              "Check the camera is on and reachable.") from None
        except StopAsyncIteration:
            raise DriverError("The camera did not send a picture.") from None
        finally:
            await gen.aclose()
