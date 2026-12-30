"""LAN discovery, at most 8 s in total. Read-only: broadcasts and GET /printer/info only.

  * Bambu: SSDP on UDP 1990 and 2021 (listen for NOTIFY + send M-SEARCH)
  * Moonraker: mDNS `_moonraker._tcp` / `_octoprint._tcp`, plus an HTTP probe of port 7125 across the
    local /24 for printers that do not advertise
  * Elegoo: UDP 3000 `M99999`
  * Snapmaker 2.0 / J1 / Artisan: UDP 20054 `discover`
  * Flashforge: UDP multicast 225.0.0.9:19000 (NOT YET VALIDATED)
Elegoo, Flashforge and Snapmaker probes are written from public protocol notes and not yet validated
on real hardware; their results carry `validated: false`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import struct
from typing import Any

import aiohttp

from . import advertise, catalogue, hostos
from .drivers import bambu_models
from .drivers.stubs import udp_probe

log = logging.getLogger("printerpilot.discovery")
TOTAL_BUDGET_S = 7.5

# Bambu SSDP DevModel codes -> catalogue model id. The table, and where each code came from, is drivers/bambu_models.py.
BAMBU_MODELS = bambu_models.MODEL_CODES


def _entry(family: str, host: str, *, serial: str | None = None, name_hint: str = "", brand_id: str | None = None,
           model_id: str | None = None, validated: bool = True) -> dict[str, Any]:
    # A Bambu whose code and serial we do not know stays an unknown Bambu. `find_model` with no model answers "the
    # family's first model", which named every unknown Bambu an "X1 Carbon" until then.
    cat = ({"brand": "Bambu Lab"} if family == "bambu" and not model_id
           else catalogue.find_model(family, brand_id, model_id) or {})
    return {"family": family, "brand": cat.get("brand", ""), "model": cat.get("name", ""),
            "shape": cat.get("shape", "corexy_enclosed"), "host": host, "serial": serial,
            "name_hint": name_hint, "already_paired": False, "validated": validated}


def parse_ssdp(data: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in data.decode("utf-8", "replace").splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            out[k.strip().lower()] = v.strip()
    return out


def bambu_from_ssdp(headers: dict[str, str]) -> dict[str, Any] | None:
    if "devmodel.bambu.com" not in headers and "bambu" not in headers.get("nt", "").lower() \
            and "bambu" not in headers.get("st", "").lower():
        return None
    host = headers.get("location", "").strip()
    if not host:
        return None
    code = headers.get("devmodel.bambu.com", "")
    serial = headers.get("usn") or None
    # The announced code first; failing that, the serial's first three characters, which name the model too (an H3C
    # has never been seen announcing itself, so a code we do not know must not hide a serial we do).
    return _entry("bambu", host, serial=serial,
                  name_hint=headers.get("devname.bambu.com", ""), brand_id="bambu",
                  model_id=bambu_models.model_from_code(code) or bambu_models.model_from_serial(serial))


SSDP_GROUP = "239.255.255.250"


def _ssdp_join_group(s: socket.socket, ifaces: list[str]) -> list[str]:
    """Join the SSDP multicast group. Mac and Linux: once, on the default interface, exactly as before. Windows (``ifaces`` given):
    once on EACH real LAN adapter, because the "default" interface of a PC with Wi-Fi, Ethernet, WSL and a VPN is often not the one
    the printer is on, and a join on the wrong one hears nothing. Returns the interfaces that took the join; raises if none did."""
    if not ifaces:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                     struct.pack("4sl", socket.inet_aton(SSDP_GROUP), socket.INADDR_ANY))
        return []
    joined, last = [], None
    for ip in ifaces:
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                         struct.pack("=4s4s", socket.inet_aton(SSDP_GROUP), socket.inet_aton(ip)))
            joined.append(ip)
        except OSError as e:
            last = e
            log.info("ssdp: could not join %s on %s: %s", SSDP_GROUP, ip, e)
    if not joined and last is not None:
        raise last
    return joined


async def ssdp_bambu(timeout: float, out: list[dict[str, Any]]) -> None:
    loop = asyncio.get_running_loop()
    windows = hostos._on_windows()
    ifaces = advertise.local_ipv4s() if windows else []
    socks: list[socket.socket] = []
    for port in (1990, 2021):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            # SO_REUSEADDR on Windows lets several programs share the port (SO_REUSEPORT does not exist there), which is what
            # a listener for a broadcast needs; it is the Mac's SO_REUSEADDR + SO_REUSEPORT pair.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            s.bind(("", port))
            _ssdp_join_group(s, ifaces)
            s.setblocking(False)
            socks.append(s)
        except OSError as e:
            log.info("ssdp port %d unavailable: %s", port, e)
            s.close()
    search = (b"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nMAN: \"ssdp:discover\"\r\n"
              b"MX: 2\r\nST: urn:bambulab-com:device:3dprinter:1\r\n\r\n")
    for s in socks:
        for port in (1990, 2021):
            # Windows sends the search out of EVERY LAN adapter in turn; elsewhere it goes out of the default one, as before.
            for ip in (ifaces or [None]):
                try:
                    if ip is not None:
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                    s.sendto(search, (SSDP_GROUP, port))
                except OSError:
                    pass
    seen: set[str] = set()

    async def listen(s: socket.socket) -> None:
        end = loop.time() + timeout
        while (left := end - loop.time()) > 0:
            try:
                data, _ = await asyncio.wait_for(loop.sock_recvfrom(s, 4096), left)
            except ConnectionResetError:
                if windows:
                    continue           # Windows reports an earlier ICMP "port unreachable" on the NEXT read; it is not the end
                return
            except (asyncio.TimeoutError, OSError):
                return
            e = bambu_from_ssdp(parse_ssdp(data))
            if e and e["host"] not in seen:
                seen.add(e["host"])
                out.append(e)

    await asyncio.gather(*(listen(s) for s in socks))
    for s in socks:
        s.close()


async def mdns(timeout: float, out: list[dict[str, Any]]) -> None:
    try:
        from zeroconf import ServiceStateChange
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
    except ImportError:
        return
    seen: set[str] = set()
    azc = AsyncZeroconf(**advertise._zeroconf_options(advertise.local_ipv4s()))
    pending: list[asyncio.Task] = []

    async def resolve(stype: str, name: str) -> None:
        info = AsyncServiceInfo(stype, name)
        if await info.async_request(azc.zeroconf, 1500):
            addrs = info.parsed_addresses()
            if addrs:
                family = "moonraker" if "moonraker" in stype else "octoprint"
                port = info.port or (7125 if family == "moonraker" else 80)
                host = addrs[0] if (family == "moonraker" and port == 7125) else f"{addrs[0]}:{port}"
                if addrs[0] in seen:
                    return
                seen.add(addrs[0])
                out.append(_entry(family, host, name_hint=name.split(".")[0],
                                         brand_id="other", model_id="klipper" if family == "moonraker" else "octoprint"))

    def handler(zeroconf, service_type, name, state_change):
        if state_change is ServiceStateChange.Added:
            pending.append(asyncio.ensure_future(resolve(service_type, name)))

    browser = AsyncServiceBrowser(azc.zeroconf, ["_moonraker._tcp.local.", "_octoprint._tcp.local."],
                                  handlers=[handler])
    try:
        await asyncio.sleep(timeout)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    finally:  # also runs if the overall deadline cancels us
        await browser.async_cancel()
        await azc.async_close()


def _local_subnet_hosts() -> list[str]:
    """Every host on the /24 around each of this machine's private IPv4 addresses (all interfaces)."""
    import ipaddress
    try:
        import ifaddr
        ips = [a.ip for ad in ifaddr.get_adapters() for a in ad.ips if isinstance(a.ip, str)]
    except Exception:
        ips = []
    if hostos._on_windows():
        ips = advertise.windows_lan_ipv4s()      # real LAN adapters only: not a /24 sweep of the WSL or Hyper-V switch
    hosts: list[str] = []
    seen_nets: set[str] = set()
    for ip in ips:
        addr = ipaddress.ip_address(ip)
        if not addr.is_private or addr.is_loopback or addr.is_link_local or addr in ipaddress.ip_network("100.64.0.0/10"):
            continue  # skip loopback, link-local and Tailscale (CGNAT) addresses
        base = ip.rsplit(".", 1)[0]
        if base in seen_nets:
            continue
        seen_nets.add(base)
        hosts += [f"{base}.{i}" for i in range(1, 255) if f"{base}.{i}" != ip]
    return hosts


async def probe_moonraker(timeout: float, out: list[dict[str, Any]]) -> None:
    hosts = _local_subnet_hosts()
    sem = asyncio.Semaphore(160)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.2)) as session:
        async def one(h: str) -> None:
            async with sem:
                try:
                    async with session.get(f"http://{h}:7125/printer/info") as r:
                        if r.status != 200:
                            return
                        info = (await r.json()).get("result", {})
                except Exception:
                    return
            out.append(_entry("moonraker", h, name_hint=info.get("hostname", ""),
                                brand_id="other", model_id="klipper"))
        try:
            await asyncio.wait_for(asyncio.gather(*(one(h) for h in hosts)), timeout)
        except asyncio.TimeoutError:
            pass


async def udp_elegoo(timeout: float, out: list[dict[str, Any]]) -> None:
    for host, data in await udp_probe(b"M99999", 3000, timeout=timeout):
        try:
            d = json.loads(data).get("Data", {})
        except ValueError:
            continue
        out.append(_entry("elegoo", host, serial=d.get("MainboardID"), name_hint=d.get("Name", ""),
                          brand_id="elegoo", validated=False))


async def udp_snapmaker2(timeout: float, out: list[dict[str, Any]]) -> None:
    for host, data in await udp_probe(b"discover", 20054, timeout=timeout):
        text = data.decode("utf-8", "replace")
        if "Snapmaker" not in text:
            continue
        out.append(_entry("snapmaker2", host, name_hint=text.split("@")[0], brand_id="snapmaker",
                          validated=False))


async def udp_flashforge(timeout: float, out: list[dict[str, Any]]) -> None:
    for host, data in await udp_probe(b"\x00" * 20, 19000, broadcast="225.0.0.9", timeout=timeout, bind_port=18002):
        name = data[:32].split(b"\x00")[0].decode("utf-8", "replace")
        if name:
            out.append(_entry("flashforge", host, name_hint=name, brand_id="flashforge", validated=False))


async def discover(paired: list[dict[str, Any]] | None = None, budget: float = TOTAL_BUDGET_S) -> list[dict[str, Any]]:
    """Run every probe in parallel under one overall deadline and merge by host.

    Probes append to their own list as they find things, so a probe that is cut off at the deadline
    still contributes what it had found.
    """
    probes = [(ssdp_bambu, 7.0), (mdns, 4.0), (probe_moonraker, 5.0), (udp_elegoo, 3.0), (udp_snapmaker2, 3.0),
              (udp_flashforge, 3.0)]
    outs: list[list[dict[str, Any]]] = [[] for _ in probes]
    tasks = [asyncio.ensure_future(fn(t, out)) for (fn, t), out in zip(probes, outs)]
    _, pending = await asyncio.wait(tasks, timeout=budget)
    for t in pending:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)   # reap cancellations quietly
    for t in tasks:
        if not t.cancelled() and t.exception():
            log.info("discovery probe failed: %r", t.exception())
    merged: dict[str, dict[str, Any]] = {}
    for out in outs:
        for e in out:
            merged.setdefault(e["host"].split(":")[0], e)
    paired = paired or []
    hosts = {p.get("host", "").split(":")[0] for p in paired}
    serials = {p.get("serial") for p in paired if p.get("serial")}
    for e in merged.values():
        e["already_paired"] = e["host"].split(":")[0] in hosts or (e["serial"] in serials if e["serial"] else False)
    return sorted(merged.values(), key=lambda e: (e["family"], e["host"]))
