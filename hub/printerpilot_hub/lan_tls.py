"""The hub's encrypted door on the home network.

A second listener, beside the plain one older apps still use, serving the SAME application over TLS. The certificate is
the hub's own: no authority could sign one for a machine on somebody's Wi-Fi, and none is needed, because every phone
already holds this hub's relay key. `GET /v1/lan/identity` names the port and the certificate's SHA-256 and signs both with
that key, so a phone knows which certificate to expect before it connects, and accepts that one and no other. Nobody
installs, approves or scans anything.

The certificate is made once and kept. If it is lost or damaged a new one is made and the signed answer changes with it.
Failing to open this door is logged and never stops the hub: the plain one stays open, whatever the switch says, and the hub
signs that it has no encrypted door, so that a phone which normally insists on one can still come in.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import ipaddress
import logging
import os
import socket
import ssl
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import hostos, paths
from .relay_identity import HubIdentity

log = logging.getLogger("printerpilot.lan")

CONTEXT = b"printerpilot.lan.tls.v1"
NONE = "none"
YEARS = 30                          # the phone pins the certificate itself; its dates mean nothing to anybody


@dataclass(frozen=True)
class LanTLS:
    port: int
    sha256: str                     # lower-case hex of the certificate (DER)

    def announce(self, ident: HubIdentity, nonce: str) -> dict[str, Any]:
        """What `/v1/lan/identity` adds: the port and certificate, signed together with the caller's nonce."""
        return {"tls": {"port": self.port, "sha256": self.sha256},
                "tls_sig": _sign(ident, nonce, f"{self.port}:{self.sha256}")}


def announce_none(ident: HubIdentity, nonce: str) -> dict[str, Any]:
    """The same, from a hub whose encrypted door did not open. Signed over the caller's nonce, so it is good for that one
    question: nobody on the way can make it up, or keep it for later."""
    return {"tls": None, "tls_sig": _sign(ident, nonce, NONE)}


def _sign(ident: HubIdentity, nonce: str, said: str) -> str:
    return base64.b64encode(ident.signing.sign(CONTEXT + nonce.encode() + b"\x00" + said.encode())).decode("ascii")


def _make() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PrinterPilot hub")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=2)).not_valid_after(now + datetime.timedelta(days=365 * YEARS))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("printerpilot-hub")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM)


def _use(path: Path) -> tuple[ssl.SSLContext, str]:
    der = x509.load_pem_x509_certificate(path.read_bytes()).public_bytes(serialization.Encoding.DER)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(path)                      # also checks that the key and the certificate belong together
    return ctx, hashlib.sha256(der).hexdigest()


def load_or_make(path: Path | None = None) -> tuple[ssl.SSLContext, str]:
    path = path or paths.lan_certificate_path()
    if path.exists():
        try:
            return _use(path)
        except (OSError, ValueError) as e:         # ssl.SSLError is an OSError
            log.error("the home-network certificate %s cannot be used (%s): making a new one", path, type(e).__name__)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)          # private from the first byte
    with os.fdopen(fd, "wb") as f:
        f.write(_make())
        f.flush()
        os.fsync(f.fileno())
    hostos.make_private(tmp, created_private=True)
    os.replace(tmp, path)
    return _use(path)


async def open_door(runner: web.AppRunner, host: str, plain_port: int,
                    port_is_free: Callable[[str, int], bool]) -> LanTLS | None:
    """Start listening. The port is announced, so any will do: the same one each time if it is free (a phone that
    remembers it need not ask again), else whatever the computer gives. None, logged, if it cannot be opened."""
    try:
        ctx, sha256 = load_or_make()
        port = next((p for p in range(plain_port + 3, plain_port + 6) if p < 65536 and port_is_free(host, p)), 0)
        sock = socket.create_server((host, port), reuse_port=False)
        try:
            await web.SockSite(runner, sock, ssl_context=ctx).start()
        except BaseException:
            sock.close()
            raise
        got = LanTLS(sock.getsockname()[1], sha256)
    except Exception as e:                          # noqa: BLE001 -- the hub must start without it; see the module docstring
        log.error("could not open the encrypted home-network door (%s: %s): apps carry on as before", type(e).__name__, e)
        return None
    log.info("PrinterPilot hub listening, encrypted, on %s:%d", host, got.port)
    return got


def on_this_computer(remote: str | None) -> bool:
    """A caller on the hub's own computer (the Mac app, the development runner): nothing it sends crosses the network."""
    try:
        ip = ipaddress.ip_address((remote or "").split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or bool(getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_loopback)


def is_plain(request: web.Request) -> bool:
    """Did this arrive over the home network in the clear? Relay requests never reach this (they have no socket)."""
    return not request.secure and not on_this_computer(request.remote)
