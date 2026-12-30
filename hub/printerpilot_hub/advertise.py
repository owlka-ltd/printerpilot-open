"""Tell the phone where this hub is, so the customer never types an address.

The hub announces itself on the local network over Bonjour as `_printerpilot._tcp`. The app looks for that
announcement. The TXT record carries the hub's `.local` name, its port and its current IPv4 address, so the
app needs no second lookup: it reads them straight off the announcement.

Failure here must never stop the hub. Bonjour is a convenience for pairing; the hub still answers by address.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import subprocess
import sys

from . import hostos

log = logging.getLogger("printerpilot.advertise")
SERVICE_TYPE = "_printerpilot._tcp.local."
PROTOCOL_VERSION = "1"


# ---- Windows (slice W4) ---------------------------------------------------------------------------------------------
# Adapters that are not the LAN a phone is on: Hyper-V / WSL / Docker / VM switches and VPN tunnels all have PRIVATE addresses, so
# without this the first address announced could be the WSL one and a phone would be told to look for the hub where it is not.
VIRTUAL_ADAPTER_WORDS = ("vethernet", "wsl", "hyper-v", "virtualbox", "vmware", "vmnet", "docker", "loopback", "pseudo",
                         "tailscale", "zerotier", "wireguard", "openvpn", "tap-windows", "vpn", "bluetooth", "npcap",
                         "host-only", "default switch")


def dns_label(name: str, fallback: str = "printerpilot-hub") -> str:
    """A computer name as ONE DNS label (letters, digits, hyphens, at most 63): ``Alex's PC`` -> ``Alex-s-PC``. Never empty and
    never ``localhost``."""
    label = re.sub(r"[^A-Za-z0-9-]+", "-", name or "").strip("-")[:63].strip("-")
    return fallback if not label or label.lower() == "localhost" else label


def windows_computer_name() -> str:
    """The name Windows shows in Settings > System > About (the DNS host name of this PC), without a domain. Asked of Windows
    first, then ``%COMPUTERNAME%``, then the socket library; never ``localhost``."""
    name = ""
    try:
        import ctypes
        n = ctypes.c_uint32(256)
        buf = ctypes.create_unicode_buffer(256)
        # ComputerNameDnsHostname = 1: unlike the NetBIOS name it is not cut to 15 characters
        if ctypes.WinDLL("kernel32", use_last_error=True).GetComputerNameExW(1, buf, ctypes.byref(n)):
            name = buf.value
    except Exception:                                                # noqa: BLE001 -- fall through to the next source
        name = ""
    for cand in (name, os.environ.get("COMPUTERNAME", ""), socket.gethostname()):
        cand = (cand or "").split(".")[0].strip()
        if cand and cand.lower() != "localhost":
            return cand
    return ""


def default_route_ipv4() -> str | None:
    """The address this PC would use to reach the internet (so, the LAN adapter a phone is on). Nothing is sent: connecting a UDP
    socket only asks the routing table."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))                                  # TEST-NET-1: never routed anywhere
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def windows_lan_ipv4s(adapters: list | None = None, default_ip: str | None = None) -> list[str]:
    """The addresses to announce on Windows, best first: the adapter holding the default route, then other real LAN adapters.
    Virtual adapters are left out unless that would leave nothing."""
    if adapters is None:
        try:
            import ifaddr
            adapters = list(ifaddr.get_adapters())
        except Exception:                                            # noqa: BLE001
            adapters = []
    default_ip = default_route_ipv4() if default_ip is None else default_ip
    real: list[str] = []
    virtual: list[str] = []
    for ad in adapters:
        label = f"{getattr(ad, 'nice_name', '')} {getattr(ad, 'name', '')}".lower()
        for a in ad.ips:
            ip = getattr(a, "ip", None)
            if not isinstance(ip, str) or not _is_lan_address(ip):
                continue
            (virtual if any(w in label for w in VIRTUAL_ADAPTER_WORDS) else real).append(ip)
    chosen = real or virtual
    if default_ip in chosen:
        chosen = [default_ip] + [i for i in chosen if i != default_ip]
    return chosen


def _is_lan_address(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private and not a.is_loopback and not a.is_link_local and a not in ipaddress.ip_network("100.64.0.0/10")


def bonjour_label() -> str:
    """The Mac's Bonjour name without `.local` (System Settings > Sharing > Local hostname). On Windows: the computer name as
    one DNS label, so the hub is ``DESKTOP-4F2K.local`` and not ``localhost.local``."""
    if hostos._on_windows():
        return dns_label(windows_computer_name())
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=3)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return socket.gethostname().split(".")[0] or "printerpilot-hub"


def computer_name() -> str:
    """What the customer calls the Mac ("My Mac"), for "PrinterPilot on ..." on the phone. Falls back to the
    Bonjour label. On Windows it is the PC's name as Settings shows it."""
    if hostos._on_windows():
        return windows_computer_name() or bonjour_label()
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=3)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return bonjour_label()


def local_ipv4s() -> list[str]:
    """This machine's private LAN addresses. Skips loopback, link-local and Tailscale (100.64/10). On Windows the adapter with
    the default route comes first and virtual adapters (WSL, Hyper-V, VPN) are left out."""
    if hostos._on_windows():
        return windows_lan_ipv4s()
    try:
        import ifaddr
        ips = [a.ip for ad in ifaddr.get_adapters() for a in ad.ips if isinstance(a.ip, str)]
    except Exception:
        ips = []
    out = []
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.is_private and not a.is_loopback and not a.is_link_local and a not in ipaddress.ip_network("100.64.0.0/10"):
            out.append(ip)
    return out


def txt_record(label: str, port: int, ips: list[str], name: str | None = None,
               hub_id: str | None = None) -> dict[str, str]:
    """`hub_id` is the hub's relay ROUTING public key (public by nature). It lets a phone that is already paired skip
    other Macs without contacting them. It is a hint, not proof: anyone can copy a public key into an announcement,
    so the phone proves identity with `GET /v1/lan/identity` before it trusts or sends anything."""
    rec = {"v": PROTOCOL_VERSION, "host": f"{label}.local", "port": str(port), "name": name or label}
    if ips:
        rec["ip"] = ips[0]
    if hub_id:
        rec["id"] = hub_id
    return rec


def _hub_id() -> str | None:
    """The routing public key, or None. Never raises: Bonjour is a convenience and must not stop the hub."""
    try:
        from .relay_identity import load_or_create
        return load_or_create().routing_pubkey_b64
    except Exception as e:
        log.warning("announcing without a hub id: %s", e)
        return None


def _zeroconf_options(ips: list[str]) -> dict:
    """Mac and Linux: zeroconf's own defaults (every interface), exactly as before. Windows: ONLY the LAN addresses chosen above,
    IPv4 only. With "all", python-zeroconf joins the multicast group on every adapter, and one that refuses (a disconnected VPN
    tunnel, a Hyper-V switch) takes the announcement down with it or answers a phone from the wrong network."""
    if not hostos._on_windows() or not ips:
        return {}
    from zeroconf import IPVersion
    return {"interfaces": list(ips), "ip_version": IPVersion.V4Only}


async def start(port: int):
    """Begin announcing. Returns an async `stop()` callable, or None if it could not (logged, never raised).

    `PRINTERPILOT_NO_BONJOUR=1` switches it off. It exists so a hub started to TEST the installer, on a Mac that already
    has a real hub, cannot announce a second "PrinterPilot Hub" to the owner's phone."""
    if os.environ.get("PRINTERPILOT_NO_BONJOUR"):
        log.info("not announcing on Bonjour: PRINTERPILOT_NO_BONJOUR is set")
        return None
    try:
        from zeroconf import ServiceInfo
        from zeroconf.asyncio import AsyncZeroconf
        label = bonjour_label()
        ips = local_ipv4s()
        if not ips:
            log.warning("not announcing on Bonjour: no LAN address found")
            return None
        info = ServiceInfo(SERVICE_TYPE, f"PrinterPilot Hub ({label}).{SERVICE_TYPE}",
                           addresses=[socket.inet_aton(i) for i in ips], port=port,
                           properties=txt_record(label, port, ips, computer_name(), _hub_id()), server=f"{label}.local.")
        azc = AsyncZeroconf(**_zeroconf_options(ips))
        await azc.async_register_service(info)
    except Exception as e:
        log.warning("not announcing on Bonjour: %s", e)
        return None
    log.info("announcing %s as %s.local:%d", SERVICE_TYPE, label, port)

    async def stop() -> None:
        try:
            await azc.async_unregister_service(info)
            await azc.async_close()
        except Exception:
            log.debug("bonjour shutdown", exc_info=True)
    return stop
