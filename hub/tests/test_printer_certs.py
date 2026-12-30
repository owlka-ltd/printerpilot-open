"""A Bambu printer's certificate is remembered from the first connection and a change is SAID, never acted on.
Everything here is a made-up server on 127.0.0.1; nothing contacts a printer."""
import asyncio
import datetime
import json
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from printerpilot_hub import paths, printer_certs
from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.printer_certs import NOTE_ID, SETTLE_S, PrinterCerts
from printerpilot_hub.rtsp import RtspError, RtspSession


def make_cert(folder, name):
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime(2026, 1, 1)
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=9999)).sign(key, hashes.SHA256()))
    f = folder / f"{name}.pem"
    f.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(f)
    return ctx


@pytest.fixture
def certs(tmp_path):
    return make_cert(tmp_path, "first"), make_cert(tmp_path, "second")


class Server:
    """Shows a certificate, notes what it is sent and whether the hub already had the certificate by then, hangs up."""
    def __init__(self, ctx):
        self.ctx, self.got, self.known_when_spoken_to = ctx, b"", None

    async def __aenter__(self):
        async def serve(r, w):
            try:
                self.got = await asyncio.wait_for(r.read(4096), 5)
                self.known_when_spoken_to = bool(printer_certs.store()._load().get("SERIAL"))
            finally:
                w.close()
        self.srv = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=self.ctx)
        self.port = self.srv.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self.srv.close()


def driver():
    d = BambuDriver({"id": "p", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "127.0.0.1", {"serial": "SERIAL"})
    d._code = "12345678"
    return d


def note_ids(d):
    return [n["id"] for n in d._model_notes()]


async def by_mqtt(d, port, monkeypatch):
    import paho.mqtt.client as mqtt
    real = mqtt.Client.connect
    monkeypatch.setattr(mqtt.Client, "connect", lambda self, host, _port, keep: real(self, host, port, keep))
    task = asyncio.create_task(d.connect({"serial": "SERIAL", "access_code": "12345678"}))
    await asyncio.sleep(0.6)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await d.close()
    monkeypatch.setattr(mqtt.Client, "connect", real)


async def by_camera(d, port, monkeypatch):
    real = asyncio.open_connection
    monkeypatch.setattr(bambu.asyncio, "open_connection", lambda host, _port, **k: real(host, port, **k))
    with pytest.raises(DriverError):
        await d.camera_stream("p").__anext__()
    monkeypatch.setattr(bambu.asyncio, "open_connection", real)


async def by_rtsps(d, port, monkeypatch):
    from printerpilot_hub.drivers import bambu_models
    monkeypatch.setattr(d, "_camera_kind", lambda: "rtsps")
    monkeypatch.setattr(bambu_models, "RTSPS_PORT", port)
    with pytest.raises(DriverError):
        await d.camera_stream("p").__anext__()


async def by_files(d, port, monkeypatch):
    real = bambu.ImplicitFTPS.connect
    monkeypatch.setattr(bambu.ImplicitFTPS, "connect", lambda self, host, _port: self._dial(host, port))

    def dial(self, host, p):           # ftplib waits for a welcome this server never sends; the TLS part is what matters
        import socket
        self.sock = socket.create_connection((host, p), 5)
    monkeypatch.setattr(bambu.ImplicitFTPS, "_dial", dial, raising=False)
    monkeypatch.setattr(bambu.ImplicitFTPS, "login", lambda self, u, pw: self.sock.sendall(pw.encode()))
    monkeypatch.setattr(bambu.ImplicitFTPS, "prot_p", lambda self: None)
    ftp = await asyncio.to_thread(d._ftp)
    await asyncio.sleep(0.2)
    ftp.sock.close()
    monkeypatch.setattr(bambu.ImplicitFTPS, "connect", real)


@pytest.mark.parametrize("way", [by_mqtt, by_camera, by_rtsps, by_files])
async def test_every_door_remembers_the_certificate_and_a_change_never_stops_it(certs, monkeypatch, way):
    first, second = certs
    d = driver()
    async with Server(first) as s:
        await way(d, s.port, monkeypatch)
        assert s.got and s.known_when_spoken_to, "remembered before anything was sent"
        assert NOTE_ID not in note_ids(d)
        await way(d, s.port, monkeypatch)
        assert NOTE_ID not in note_ids(d)
    async with Server(second) as s:
        await way(d, s.port, monkeypatch)
        assert s.got, "a changed certificate must not stop the hub talking to the printer"
        assert note_ids(d).count(NOTE_ID) == 1
    async with Server(first) as s:
        await way(d, s.port, monkeypatch)
        assert NOTE_ID not in note_ids(d), "the original is back"


async def test_the_page_says_so_whether_or_not_the_printer_is_answering(monkeypatch):
    d = driver()
    printer_certs.store()._note("SERIAL", "status", "a")
    printer_certs.store()._note("SERIAL", "status", "b")
    assert [n["id"] for n in (await d.status())["notes"]].count(NOTE_ID) == 1
    d._state, d._connected, d._last_msg = {"gcode_state": "RUNNING"}, True, bambu.time.monotonic()
    p = await d.status()
    assert p["state"] == "printing" and [n["id"] for n in p["notes"]].count(NOTE_ID) == 1


def test_a_new_certificate_settles_after_a_week_of_being_the_only_one(tmp_path):
    t = [1000.0]
    c = PrinterCerts(tmp_path / "c.json", clock=lambda: t[0])
    c._note("S", "status", "a")
    c._note("S", "status", "b")
    t[0] += SETTLE_S - 1
    c._note("S", "status", "b")
    assert c.changed("S")
    c._note("S", "status", "c")                 # a third one starts the week again
    t[0] += 2
    c._note("S", "status", "c")
    assert c.changed("S")
    t[0] += SETTLE_S
    c._note("S", "status", "c")
    assert not c.changed("S")
    c._note("S", "status", "a")
    assert c.changed("S"), "the new one is now the remembered one"


def test_the_note_goes_after_a_week_even_if_that_service_is_never_used_again(tmp_path):
    """What the note promises. Mutation: clear it only when the service next connects."""
    t = [1000.0]
    c = PrinterCerts(tmp_path / "c.json", clock=lambda: t[0])
    c._note("S", "files", "a")
    c._note("S", "files", "b")
    t[0] += SETTLE_S - 1
    assert c.changed("S")
    t[0] += 1
    assert not c.changed("S")


def test_it_is_remembered_across_a_restart_and_per_printer_and_service(tmp_path):
    p = tmp_path / "c.json"
    PrinterCerts(p)._note("S", "status", "a")
    c = PrinterCerts(p)
    c._note("S", "camera", "b")
    c._note("T", "status", "z")
    assert not c.changed("S") and not c.changed("T")
    c._note("S", "status", "x")
    assert PrinterCerts(p).changed("S") and not PrinterCerts(p).changed("T")


async def test_entering_the_access_code_again_accepts_the_printer(monkeypatch):
    from printerpilot_hub import manager as m
    from printerpilot_hub.credentials import MemoryStore
    from fakes import ManagedFake
    monkeypatch.setattr(m, "RECONNECT_WAIT_S", 0)
    mgr = m.Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    mgr.entries["p"] = {"id": "p", "name": "A1", "family": "bambu", "host": "127.0.0.1", "options": {"serial": "SERIAL"}}
    store = printer_certs.store()
    store._note("SERIAL", "status", "a")
    store._note("SERIAL", "status", "b")
    await mgr.reconfigure("p", {"host": "127.0.0.1"})
    assert store.changed("SERIAL"), "changing something else accepts nothing"
    await mgr.reconfigure("p", {"credentials": {"access_code": "12345678"}})
    assert not store.changed("SERIAL")
    await mgr.stop()


@pytest.mark.parametrize("sock", [None, object(), type("S", (), {"getpeercert": lambda self, binary_form: None})()])
def test_trouble_here_never_reaches_the_connection(tmp_path, sock):
    c = PrinterCerts(tmp_path / "c.json")
    c.note("S", "status", sock)
    assert not c.changed("S")
    (tmp_path / "d.json").write_text("{nope")
    d = PrinterCerts(tmp_path / "d.json")
    d._note("S", "status", "a")
    assert json.loads((tmp_path / "d.json").read_text())["S"]["status"]["sha256"] == "a"


def test_an_unwritable_store_never_reaches_the_connection(tmp_path, monkeypatch):
    c = PrinterCerts(tmp_path / "c.json")
    monkeypatch.setattr(c, "_save", lambda: (_ for _ in ()).throw(OSError("full")))
    c.note("S", "status", type("S", (), {"getpeercert": lambda self, binary_form: b"der"})())
    assert paths.printer_certs_path().name == "printer_certs.json"


async def test_other_cameras_are_unaffected(certs):
    async with Server(certs[0]) as s:
        with pytest.raises(RtspError):
            await RtspSession("127.0.0.1", s.port, "/", tls=True).open()
    assert printer_certs.store()._load() == {}
