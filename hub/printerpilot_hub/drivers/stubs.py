"""NOT YET VALIDATED drivers: discovery and "watch" detection only.

Creality (ws 9999), Elegoo SDCP (UDP 3000 / ws 3030), PrusaLink, Flashforge (8898), Anycubic,
OctoPrint, Snapmaker 2.0/J1/Artisan (HTTP 8080).

Wave 1 contract: these never send a command, never claim a state they have not read, and are never
above the "watch" tier. Each one has only been written from public protocol notes; none has been run
against real hardware, so the status they report is deliberately minimal ("offline" plus an alert
saying the driver is unvalidated). Wave 3 replaces them one by one, each against a real printer.
"""
from __future__ import annotations

import asyncio
import socket
from datetime import datetime, timezone
from typing import Any

import aiohttp

from ..models import iso
from .base import Driver, Unsupported


class StubDriver(Driver):
    validated = False
    probe_port: int = 0
    probe_http_path: str | None = None
    note = "Driver not yet validated on real hardware; showing reachability only."

    def __init__(self, identity, host, options=None):
        super().__init__(identity, host, options)
        self._reachable = False

    async def connect(self, creds: dict[str, Any] | None = None) -> None:
        self._reachable = await self.probe()

    async def close(self) -> None:
        return None

    async def probe(self) -> bool:
        """Read-only reachability probe (TCP connect, or an HTTP GET for HTTP families)."""
        host, port = (self.host.rsplit(":", 1) + [None])[:2] if ":" in self.host else (self.host, None)
        port = int(port) if port else self.probe_port
        try:
            if self.probe_http_path:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as s:
                    async with s.get(f"http://{host}:{port}{self.probe_http_path}") as r:
                        return r.status < 500
            _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 4)
            w.close()
            return True
        except Exception:
            return False

    @property
    def capabilities(self) -> list[str]:
        return ["status"]

    async def capability_check(self) -> dict[str, Any]:
        ok = await self.probe()
        return {"tier": "watch", "capabilities": ["status"],
                "checks": [{"name": "reachable", "ok": ok, "detail": f"{self.family} port {self.probe_port}"},
                           {"name": "validated", "ok": False, "detail": self.note}]}

    async def status(self) -> dict[str, Any]:
        p = self._blank()
        p["tier"] = "watch"
        p["capabilities"] = ["status"]
        p["online"] = self._reachable
        p["state"] = "offline"  # we have not read a state, so we do not claim one
        p["alerts"] = [{"id": "unvalidated-driver", "at": iso(datetime.now(timezone.utc)),
                        "level": "info", "text": self.note}]
        return p

    async def send(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        raise Unsupported(action, "This printer type is watch-only for now.")


class CrealityDriver(StubDriver):
    family = "creality"
    probe_port = 9999


class ElegooDriver(StubDriver):
    family = "elegoo"
    probe_port = 3030


class PrusaLinkDriver(StubDriver):
    family = "prusalink"
    probe_port = 80
    probe_http_path = "/api/version"


class FlashforgeDriver(StubDriver):
    family = "flashforge"
    probe_port = 8898


class AnycubicDriver(StubDriver):
    family = "anycubic"
    probe_port = 18910


class OctoPrintDriver(StubDriver):
    family = "octoprint"
    probe_port = 80
    probe_http_path = "/api/version"


class Snapmaker2Driver(StubDriver):
    family = "snapmaker2"
    probe_port = 8080


# --- UDP discovery probes (shared by discovery.py). Unvalidated; each returns raw candidates. ---

async def udp_probe(payload: bytes, port: int, *, broadcast: str = "255.255.255.255", timeout: float = 3.0,
                    bind_port: int = 0) -> list[tuple[str, bytes]]:
    """Send one UDP broadcast and collect replies for `timeout` seconds. Read-only discovery."""
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setblocking(False)
    try:
        sock.bind(("", bind_port))
        sock.sendto(payload, (broadcast, port))
    except OSError:
        sock.close()
        return []
    replies: list[tuple[str, bytes]] = []
    end = loop.time() + timeout
    while (left := end - loop.time()) > 0:
        try:
            data, addr = await asyncio.wait_for(loop.sock_recvfrom(sock, 4096), left)
            replies.append((addr[0], data))
        except (asyncio.TimeoutError, OSError):
            break
    sock.close()
    return replies


ALL_STUBS = (CrealityDriver, ElegooDriver, PrusaLinkDriver, FlashforgeDriver, AnycubicDriver,
             OctoPrintDriver, Snapmaker2Driver)
