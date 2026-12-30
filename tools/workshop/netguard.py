"""Loopback-only network guard for the made-up workshop.

Installed in-process (before anything else is imported) in the workshop hub and in the fake printers. It refuses, at the
socket layer, every connect, sendto and name lookup that is not to the loopback interface, and logs the refusal to
`$OUT/blocked_network.jsonl` so a test can read what was attempted. It also REDIRECTS the Bambu driver's fixed ports
(MQTT 8883, FTPS 990, camera 6000, RTSPS 322) on 127.0.0.1 to the fake Bambu printer's ports, because ports below 1024
cannot be bound without root and the driver has no port setting. Nothing in the hub's own code is changed for this.

Threat model: accidents. A sandbox hub that, through some code path nobody thought of, reaches a real printer, the LAN, a
cloud or a model. It is not a sandbox against code that deliberately bypasses Python's socket module (a C extension or a
child process); the workshop test checks the hub's process tree with psutil for that.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import threading
import time
import traceback

_LOCK = threading.Lock()
_INSTALLED = False
_REDIRECT: dict[int, int] = {}
# A second Bambu printer on its own loopback address (the opt-in H3C on 127.0.0.2): "host:port" -> port on 127.0.0.1, and
# every other port of that address to the same port on 127.0.0.1 (macOS answers only 127.0.0.1 unless aliased).
_HOST_REDIRECT: dict[tuple[str, int], int] = {}
_HOST_ALIAS: set[str] = set()
_LOG_PATH: str | None = None
LOOPBACK_NAMES = {"localhost", "localhost.", "ip6-localhost"}


def _is_loopback_host(host) -> bool:
    if host is None:
        return False
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    host = str(host).strip("[]")
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _note(kind: str, target) -> None:
    if not _LOG_PATH:
        return
    row = {"ts": time.time(), "pid": os.getpid(), "kind": kind, "target": repr(target)[:200],
           "where": "".join(traceback.format_stack(limit=6)[:-2])[-1200:]}
    with _LOCK:
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


class BlockedByWorkshop(OSError):
    pass


def _check_address(sock, address, kind):
    """Returns the (possibly redirected) address, or raises. AF_UNIX is allowed (local IPC, no network)."""
    fam = getattr(sock, "family", None)
    if fam == getattr(socket, "AF_UNIX", object()):
        return address
    if not isinstance(address, tuple) or not address:
        _note(kind, address)
        raise BlockedByWorkshop(f"made-up workshop: {kind} to {address!r} refused (not loopback)")
    host = address[0]
    if not _is_loopback_host(host):
        _note(kind, address)
        raise BlockedByWorkshop(f"made-up workshop: {kind} to {host!r} refused (not loopback)")
    if kind == "connect" and len(address) >= 2 and str(host) in _HOST_ALIAS:
        port = _HOST_REDIRECT.get((str(host), int(address[1])), address[1])
        return ("127.0.0.1", port, *address[2:])
    if kind == "connect" and len(address) >= 2 and address[1] in _REDIRECT:
        address = (address[0], _REDIRECT[address[1]], *address[2:])
    return address


def add_redirects(redirect: dict) -> None:
    """`{"8883": port}` redirects that port on loopback; `{"127.0.0.2:8883": port}` redirects it for that address only, and
    every other port of that address goes to the same port on 127.0.0.1."""
    for k, v in redirect.items():
        if ":" in str(k):
            h, p = str(k).rsplit(":", 1)
            _HOST_REDIRECT[(h, int(p))] = int(v)
            _HOST_ALIAS.add(h)
        else:
            _REDIRECT[int(k)] = int(v)


def install(log_path: str | None = None, redirect: dict[int, int] | None = None) -> None:
    """Idempotent. `redirect` maps a destination port on loopback to another (Bambu's fixed ports to the fakes)."""
    global _INSTALLED, _LOG_PATH
    _LOG_PATH = log_path or _LOG_PATH
    if redirect:
        add_redirects(redirect)
    if _INSTALLED:
        return
    _INSTALLED = True
    S = socket.socket
    orig_connect, orig_connect_ex = S.connect, S.connect_ex
    orig_sendto = S.sendto
    orig_gai = socket.getaddrinfo

    def connect(self, address):
        return orig_connect(self, _check_address(self, address, "connect"))

    def connect_ex(self, address):
        return orig_connect_ex(self, _check_address(self, address, "connect"))

    def sendto(self, data, *args):
        address = args[-1]
        _check_address(self, address, "sendto")
        return orig_sendto(self, data, *args)

    def getaddrinfo(host, port, *args, **kwargs):
        if host is not None and not _is_loopback_host(host):
            _note("getaddrinfo", (host, port))
            raise socket.gaierror(socket.EAI_NONAME, f"made-up workshop: lookup of {host!r} refused (not loopback)")
        if isinstance(port, int) and port in _REDIRECT and host is not None:
            pass        # the redirect happens at connect, so a resolved tuple still carries the original port
        return orig_gai(host, port, *args, **kwargs)

    S.connect, S.connect_ex, S.sendto = connect, connect_ex, sendto
    socket.getaddrinfo = getaddrinfo
    # asyncio datagram endpoints use sendto on the raw socket (covered); create_connection resolves through getaddrinfo
    # (covered) and connects through sock.connect (covered).


def install_from_env() -> None:
    redirect = json.loads(os.environ.get("PP_WORKSHOP_PORT_REDIRECT") or "{}")
    install(os.environ.get("PP_WORKSHOP_BLOCK_LOG"), redirect)
